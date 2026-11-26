"""Plain-language advice per instrument, the paper journal, and the trust scorecard.
The advisor never places orders."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import apply_band, run, stats
from .data import quality

ROOT = Path(__file__).resolve().parent.parent

LABELS = {
    "tsmom": "Momentum (1/3/6/12-month returns)",
    "ma_trend": "Trend (50/200-day averages)",
    "breakout": "Breakout (55/20-day channel)",
    "macro": "Macro (real yields + dollar)",
    "pullback": "Dip-buy RSI(2) [experimental]",
}


def big_move(cfg: dict) -> float:
    """Daily move that counts as suspicious: crypto really does move 12%+ in a day."""
    return 0.25 if cfg.get("category") == "Crypto" else 0.12


def journal_path(inst_id: str) -> Path:
    d = ROOT / "data" / "journals"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{inst_id.replace('/', '_')}.csv"


def _word(x: float) -> str:
    if x >= 0.5:
        return "bullish"
    if x > 0:
        return "mildly bullish"
    if x == 0:
        return "neutral"
    if x > -0.5:
        return "mildly bearish"
    return "bearish"


def advise(df: pd.DataFrame, sig: pd.DataFrame, cfg: dict) -> dict:
    banded = apply_band(sig["exposure"], cfg["rebalance_band"])
    row, px = sig.iloc[-1], df.iloc[-1]
    pos_now, pos_prev = float(banded.iloc[-1]), float(banded.iloc[-2])

    if pos_now == 0 and pos_prev == 0:
        action = "STAY OUT"
    elif pos_now == 0:
        action = "EXIT (sell everything)"
    elif pos_prev == 0:
        action = "ENTER LONG" if pos_now > 0 else "ENTER SHORT"
    elif abs(pos_now) > abs(pos_prev):
        action = "ADD"
    elif abs(pos_now) < abs(pos_prev):
        action = "REDUCE"
    else:
        action = "HOLD"

    close = float(px["close"])
    a20 = float(row["atr20"])
    stop = close - 2.5 * a20 if pos_now > 0 else (close + 2.5 * a20 if pos_now < 0 else None)

    c = df["close"]
    ma200 = c.rolling(200).mean().iloc[-1]
    n = len(c)
    facts = {
        "price": close,
        "vs_200d_avg": close / ma200 - 1 if n >= 200 else np.nan,
        "ret_1m": c.iloc[-1] / c.iloc[-22] - 1 if n > 22 else np.nan,
        "ret_12m": c.iloc[-1] / c.iloc[-253] - 1 if n > 253 else np.nan,
        "from_peak": c.iloc[-1] / c.iloc[-504:].max() - 1,
        "vol20": float(row["vol20"]),
        "vol_1y_median": float(sig["vol20"].iloc[-252:].median()),
        "cash_rate": float(df["cash_rate"].iloc[-1]) if "cash_rate" in df else np.nan,
    }
    if "real_yield" in df and df["real_yield"].notna().any():
        facts["real_yield"] = float(df["real_yield"].iloc[-1])
        facts["real_yield_20d_chg"] = float(df["real_yield"].iloc[-1] - df["real_yield"].iloc[-21])
        facts["usd_20d_chg"] = float(df["usd"].iloc[-1] / df["usd"].iloc[-21] - 1)
    if "volume" in df and df["volume"].notna().any():
        facts["avg_volume_20d"] = float(df["volume"].iloc[-20:].mean())
    comps = {k: float(row[k]) for k in LABELS if cfg["weights"].get(k, 0) != 0 or k == "pullback"}
    return {
        "id": cfg["id"], "name": cfg.get("name", cfg["id"]),
        "date": str(sig.index[-1].date()), "action": action,
        "stance": "LONG" if pos_now > 0 else "SHORT" if pos_now < 0 else "FLAT",
        "exposure": pos_now, "score": float(row["score"]),
        "capital_in": pos_now * cfg["capital"], "safety_stop": stop,
        "components": comps, "facts": facts, "quality": quality(df, big_move=big_move(cfg)),
    }


# ---------------------------------------------------------------- journal
def record(advice: dict, journal: Path) -> pd.DataFrame:
    """Append today's advice. The FIRST advice for a date is kept - re-runs never rewrite history."""
    journal.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "date": advice["date"], "close": advice["facts"]["price"], "score": advice["score"],
        "position": advice["exposure"], "action": advice["action"],
        **{f"c_{k}": v for k, v in advice["components"].items()},
        "logged_at": pd.Timestamp.now("UTC").isoformat(timespec="seconds"),
    }
    j = pd.read_csv(journal) if journal.exists() else pd.DataFrame()
    if len(j) and advice["date"] in set(j["date"].astype(str)):
        return j
    j = pd.concat([j, pd.DataFrame([row])], ignore_index=True)
    j.to_csv(journal, index=False)
    return j


def scorecard(df: pd.DataFrame, sig: pd.DataFrame, cfg: dict, journal: Path) -> dict:
    """Grade the advisor on its LIVE paper record, not its backtest."""
    t = cfg["trust"]
    if not journal.exists():
        return {"status": "PAPER ONLY - no journal yet", "days": 0, "notes": []}
    j = pd.read_csv(journal, parse_dates=["date"]).set_index("date").sort_index()
    days = len(j)
    notes = []
    pos = j["position"].reindex(df.index).ffill().loc[j.index[0]:].fillna(0)
    live = run(df.loc[pos.index], pos, cfg["cost_bps"], band=0.0)
    r, bh = live["strategy"].iloc[1:], live["ret"].iloc[1:]
    s, sb = stats(r), stats(bh)

    recomputed = apply_band(sig["exposure"], cfg["rebalance_band"]).reindex(j.index)
    mism = int(((recomputed - j["position"]).abs() > 0.05).sum())
    if mism:
        notes.append(f"{mism} day(s) where logged advice differs from recomputed advice - investigate.")

    q = quality(df, big_move=big_move(cfg))
    checks = {
        "data feed is clean (no big gaps, liquid)": q["ok"],
        f"at least {t['min_days']} live days": days >= t["min_days"],
        f"max drawdown better than {t['max_drawdown']:.0%}": bool(bool(s) and s["MaxDD"] > t["max_drawdown"]),
        "risk-adjusted return >= buy-and-hold": bool(bool(s) and bool(sb) and
            (s.get("Sharpe") or -9) >= (sb.get("Sharpe") or -9) - t["sharpe_tolerance"]),
        "logged advice matches recomputation": mism <= t["max_mismatches"],
    }
    if all(checks.values()) and days >= t["trusted_days"]:
        status = "TRUSTED (small size)"
    elif all(checks.values()):
        status = "PROBATION (real money at 10-25% of planned size)"
    else:
        status = "PAPER ONLY - do not trade real money on this yet"
    return {"status": status, "days": days, "checks": checks, "live": s, "buyhold": sb,
            "live_return": float((1 + r).prod() - 1) if len(r) else 0.0,
            "bh_return": float((1 + bh).prod() - 1) if len(bh) else 0.0, "notes": notes}


# ---------------------------------------------------------------- text
def _pct(x, fmt="{:+.1%}"):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else fmt.format(x)


def render(advice: dict, card: dict, cfg: dict) -> str:
    f, cur = advice["facts"], cfg["currency"]
    pcur = cfg.get("price_currency", cur)
    L = [f"## {advice['name']} ({advice['id']}) - {advice['date']} close", "",
         f"**Trust status: {card['status']}** ({card['days']} live day(s) logged)", ""]
    q = advice.get("quality", {})
    if q and not q["ok"]:
        L += ["> **DATA WARNING - signals on this instrument are unreliable:** " + "; ".join(q["flags"]) + ".", ""]
    L += [
         f"### Advice: {advice['action']}",
         f"- Stance **{advice['stance']}**, exposure **{advice['exposure']:.0%}** of trading capital "
         f"({cur} {advice['capital_in']:,.0f} of {cur} {cfg['capital']:,.0f}), no leverage",
         f"- Blended score {advice['score']:+.2f} (-1 bearish ... +1 bullish; below ±{cfg['min_score']} = no trade)"]
    if advice["safety_stop"]:
        L.append(f"- Safety stop (2.5 x ATR): {advice['safety_stop']:,.2f}")
    L += ["", "### Why"]
    for k, v in advice["components"].items():
        L.append(f"- {LABELS[k]}: {_word(v)} ({v:+.2f}, weight {cfg['weights'].get(k, 0):.0%})")
    L += ["", "### Market facts",
          f"- Price {f['price']:,.2f} {pcur} | vs 200-day avg {_pct(f['vs_200d_avg'])} | 1-month {_pct(f['ret_1m'])} | "
          f"12-month {_pct(f['ret_12m'])} | from 2-year peak {_pct(f['from_peak'])}",
          f"- Volatility (20d, annualised) {_pct(f['vol20'], '{:.0%}')} vs 1-year median {_pct(f['vol_1y_median'], '{:.0%}')}",
          f"- Cash alternative earns {f['cash_rate']:.2f}% a year ({cfg.get('cash_label', 'cash')})"]
    if "real_yield" in f:
        L.append(f"- 10y US real yield {f['real_yield']:.2f}% ({f['real_yield_20d_chg']:+.2f} pts in 20d) | "
                 f"broad dollar {f['usd_20d_chg']:+.1%} in 20d")
    if "avg_volume_20d" in f:
        L.append(f"- Average daily volume (20d): {f['avg_volume_20d']:,.0f} units")
    if card.get("checks"):
        L += ["", "### Trust checks (live paper record)"]
        L += [f"- [{'x' if ok else ' '}] {k}" for k, ok in card["checks"].items()]
        L.append(f"- Paper return since start {card['live_return']:+.1%} vs buy-and-hold {card['bh_return']:+.1%}")
        L += [f"- NOTE: {n}" for n in card["notes"]]
    return "\n".join(L)
