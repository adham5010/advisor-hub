"""Profit ("revenue") and falls (drawdowns) in real dollars.

Two views:
  backtest  what the advisor's rules would have made/lost on `capital`
            over recent windows (1y, 3y, since out-of-sample start).
  live      the paper journal's actual record so far, marked to the latest
            price (including intraday), with a stop-distance alert.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .backtest import apply_band, run
from .data import live_price


def ledger(df: pd.DataFrame, position: pd.Series, capital: float, cost_bps: float) -> pd.DataFrame:
    bt = run(df.loc[position.index], position, cost_bps, band=0.0)
    eq = capital * bt["equity"] / bt["equity"].iloc[0]
    out = pd.DataFrame({"position": bt["position"], "close": df.loc[position.index, "close"],
                        "equity": eq})
    out["pnl_day"] = out["equity"].diff().fillna(0)
    out["peak"] = out["equity"].cummax()
    out["fall"] = out["equity"] - out["peak"]
    return out


def trades(led: pd.DataFrame) -> list[dict]:
    """Each run of non-zero position is one trade. Entry/exit are decided at the
    close of those days; P&L is the equity change between them (after costs)."""
    pos, eq, px, idx = (led["position"].to_numpy(), led["equity"].to_numpy(),
                        led["close"].to_numpy(), led.index)
    res, start = [], None
    for i in range(len(led)):
        if pos[i] != 0 and start is None:
            start = i
        elif pos[i] == 0 and start is not None:
            res.append({"entry": str(idx[start].date()), "exit": str(idx[i].date()),
                        "entry_price": float(px[start]), "exit_price": float(px[i]),
                        "avg_exposure": float(pos[start:i].mean()),
                        "pnl": float(eq[i] - eq[start])})
            start = None
    if start is not None:
        res.append({"entry": str(idx[start].date()), "exit": "open",
                    "entry_price": float(px[start]), "exit_price": float(px[-1]),
                    "avg_exposure": float(pos[start:].mean()),
                    "pnl": float(eq[-1] - eq[start])})
    return res


def summarize(led: pd.DataFrame, capital: float) -> dict:
    if led.empty:
        return {}
    eq = led["equity"]
    worst_i = led["fall"].idxmin()
    peak_i = eq.loc[:worst_i].idxmax()
    tr = trades(led)
    closed = [t for t in tr if t["exit"] != "open"]
    wins = [t for t in closed if t["pnl"] > 0]
    return {
        "start": str(led.index[0].date()), "end": str(led.index[-1].date()),
        "capital": capital, "equity": float(eq.iloc[-1]),
        "revenue": float(eq.iloc[-1] - capital), "revenue_pct": float(eq.iloc[-1] / capital - 1),
        "max_fall": float(led["fall"].min()),
        "max_fall_pct": float((eq / eq.cummax() - 1).min()),
        "max_fall_from": str(peak_i.date()), "max_fall_to": str(worst_i.date()),
        "current_fall": float(led["fall"].iloc[-1]),
        "current_fall_pct": float(eq.iloc[-1] / eq.max() - 1),
        "best_day": float(led["pnl_day"].max()), "worst_day": float(led["pnl_day"].min()),
        "trades_closed": len(closed), "win_rate": len(wins) / len(closed) if closed else np.nan,
        "gross_won": float(sum(t["pnl"] for t in wins)),
        "gross_lost": float(sum(t["pnl"] for t in closed if t["pnl"] <= 0)),
        "open_trade": tr[-1] if tr and tr[-1]["exit"] == "open" else None,
        "buyhold_revenue": float(capital * (led["close"].iloc[-1] / led["close"].iloc[0] - 1)),
        "buyhold_max_fall_pct": float((led["close"] / led["close"].cummax() - 1).min()),
    }


def backtest_view(df, sig, cfg) -> dict:
    pos = apply_band(sig["exposure"], cfg["rebalance_band"]).iloc[252:]   # skip indicator warm-up
    end = df.index[-1]
    windows = {
        "last 12 months": end - pd.DateOffset(years=1),
        "last 3 years": end - pd.DateOffset(years=3),
        f"since {cfg['oos_start'][:4]} (out-of-sample)": pd.Timestamp(cfg["oos_start"]),
    }
    out = {}
    for name, start in windows.items():
        p = pos.loc[start:]
        if len(p) < 40:
            continue
        label = name if p.index[0] <= start + pd.Timedelta(days=10) else f"{name} (data from {p.index[0].date()})"
        out[label] = summarize(ledger(df, p, cfg["capital"], cfg["cost_bps"]), cfg["capital"])
    return out


def live_view(df, sig, cfg, journal) -> dict:
    if not journal.exists():
        return {"days": 0}
    j = pd.read_csv(journal, parse_dates=["date"]).set_index("date").sort_index()
    pos = j["position"].reindex(df.index).ffill().loc[j.index[0]:].fillna(0)
    led = ledger(df, pos, cfg["capital"], cfg["cost_bps"])
    s = summarize(led, cfg["capital"])
    s["days"] = len(j)

    # mark-to-market on the latest (possibly intraday) price
    lp = live_price(cfg["id"])
    cur_pos = float(pos.iloc[-1])
    s["live"] = None
    if lp:
        last_close = float(df["close"].iloc[-1])
        move = lp["price"] / last_close - 1
        intraday_pnl = cur_pos * s["equity"] * move
        from .advisor import advise
        adv = advise(df, sig, cfg)
        stop = adv["safety_stop"]
        alert = None
        if cur_pos > 0 and stop and lp["price"] <= stop:
            alert = f"PRICE {lp['price']:,.2f} IS BELOW THE SAFETY STOP {stop:,.2f} - exit per the rules."
        elif cur_pos > 0 and move <= -0.02:
            alert = f"{cfg.get('name', cfg['id'])} is down {move:.1%} since the last close while you hold {cur_pos:.0%}."
        s["live"] = {
            "price": lp["price"], "as_of": lp["fetched_utc"], "last_close": last_close,
            "move_since_close": move, "position": cur_pos,
            "intraday_pnl": intraday_pnl, "equity_now": s["equity"] + intraday_pnl,
            "safety_stop": stop, "alert": alert,
        }
    return s


# ---------------------------------------------------------------- text
CUR = "$"


def _m(x: float) -> str:
    if abs(x) < 0.005:
        return f"{CUR} 0.00"
    return f"-{CUR} {abs(x):,.2f}" if x < 0 else f"+{CUR} {x:,.2f}"


def render(bt: dict, live: dict, cfg: dict) -> str:
    global CUR
    CUR = cfg["currency"]
    cap = cfg["capital"]
    L = [f"### Revenue & falls: {cfg.get('name', cfg['id'])} ({cfg['id']})", ""]

    L.append("**Live paper account**")
    if not live.get("days"):
        L.append("- No journal yet. Run `daily` to start the record.")
    else:
        L.append(f"- Tracking since {live['start']} ({live['days']} logged day(s)), start capital {CUR} {cap:,.0f}")
        L.append(f"- **Revenue: {_m(live['revenue'])} ({live['revenue_pct']:+.2%})**, equity {CUR} {live['equity']:,.2f}")
        L.append(f"- Biggest fall: {_m(live['max_fall'])} ({live['max_fall_pct']:+.2%}) | "
                 f"current fall from peak: {_m(live['current_fall'])} ({live['current_fall_pct']:+.2%})")
        L.append(f"- Buy-and-hold over the same days: {_m(live['buyhold_revenue'])}")
        lv = live.get("live")
        if lv:
            L.append(f"- Latest price {lv['price']:,.2f} ({lv['move_since_close']:+.2%} vs last close {lv['last_close']:,.2f}), "
                     f"position {lv['position']:.0%}, open P&L today {_m(lv['intraday_pnl'])}")
            if lv["safety_stop"]:
                L.append(f"- Safety stop {lv['safety_stop']:,.2f} ({lv['price'] / lv['safety_stop'] - 1:+.1%} away)")
            L.append(f"- **ALERT: {lv['alert']}**" if lv["alert"] else "- No alerts.")
    L.append("")

    L.append(f"**What the rules would have done with {CUR} {cap:,.0f} (backtest, after costs)**")
    L.append("| Window | Revenue | Biggest fall | When | Trades (win rate) | Buy & hold revenue | B&H biggest fall |")
    L.append("|---|---|---|---|---|---|---|")
    for name, s in bt.items():
        wr = "n/a" if np.isnan(s["win_rate"]) else f"{s['win_rate']:.0%}"
        L.append(f"| {name} | {_m(s['revenue'])} ({s['revenue_pct']:+.1%}) | {_m(s['max_fall'])} ({s['max_fall_pct']:+.1%}) | "
                 f"{s['max_fall_from']} -> {s['max_fall_to']} | {s['trades_closed']} ({wr}) | "
                 f"{_m(s['buyhold_revenue'])} | {s['buyhold_max_fall_pct']:+.1%} |")
    return "\n".join(L)
