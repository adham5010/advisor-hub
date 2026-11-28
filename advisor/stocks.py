"""Daily Top-15 US stocks (single companies, not ETFs).

Separate from the ETF Top-7 and the monthly plan: it never changes those.
Same method as the ETF rotation, applied to ~100 of the largest US companies:
  momentum = average of 3/6/12-month returns / 6-month volatility (risk-adjusted)
  eligible = above its 200-day average, positive momentum, 1+ year of history,
             very liquid (>= $100M traded a day on average)
  diversify = at most 4 per sector
  stability = a stock already in yesterday's list stays while it is eligible and
              inside the top 25, so the list does not churn on small daily wiggles.
No lookahead: everything uses completed daily closes only.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .data import fetch_yahoo, drop_incomplete_bar

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "data" / "stocks"
STATE = DIR / "state.json"
HISTORY = DIR / "history.csv"
TOP_N, BUFFER, PER_SECTOR, MIN_DVOL, START = 15, 25, 4, 100e6, "2009-01-01"

STOCKS = [  # (ticker, name, sector) - large, liquid US companies, all tradable on eToro
    ("AAPL", "Apple", "Tech"), ("MSFT", "Microsoft", "Tech"), ("NVDA", "Nvidia", "Tech"), ("AVGO", "Broadcom", "Tech"),
    ("ORCL", "Oracle", "Tech"), ("CRM", "Salesforce", "Tech"), ("ADBE", "Adobe", "Tech"), ("AMD", "AMD", "Tech"),
    ("CSCO", "Cisco", "Tech"), ("ACN", "Accenture", "Tech"), ("IBM", "IBM", "Tech"), ("INTC", "Intel", "Tech"),
    ("QCOM", "Qualcomm", "Tech"), ("TXN", "Texas Instruments", "Tech"), ("NOW", "ServiceNow", "Tech"),
    ("INTU", "Intuit", "Tech"), ("AMAT", "Applied Materials", "Tech"), ("MU", "Micron", "Tech"),
    ("LRCX", "Lam Research", "Tech"), ("PLTR", "Palantir", "Tech"), ("PANW", "Palo Alto Networks", "Tech"),
    ("ANET", "Arista Networks", "Tech"), ("KLAC", "KLA", "Tech"),
    ("GOOGL", "Alphabet", "Communication"), ("META", "Meta Platforms", "Communication"), ("NFLX", "Netflix", "Communication"),
    ("DIS", "Disney", "Communication"), ("TMUS", "T-Mobile US", "Communication"), ("VZ", "Verizon", "Communication"),
    ("T", "AT&T", "Communication"), ("CMCSA", "Comcast", "Communication"),
    ("AMZN", "Amazon", "Consumer"), ("TSLA", "Tesla", "Consumer"), ("HD", "Home Depot", "Consumer"),
    ("MCD", "McDonald's", "Consumer"), ("NKE", "Nike", "Consumer"), ("LOW", "Lowe's", "Consumer"),
    ("SBUX", "Starbucks", "Consumer"), ("BKNG", "Booking Holdings", "Consumer"), ("TJX", "TJX", "Consumer"),
    ("WMT", "Walmart", "Staples"), ("COST", "Costco", "Staples"), ("PG", "Procter & Gamble", "Staples"),
    ("KO", "Coca-Cola", "Staples"), ("PEP", "PepsiCo", "Staples"), ("PM", "Philip Morris", "Staples"),
    ("MO", "Altria", "Staples"), ("MDLZ", "Mondelez", "Staples"), ("CL", "Colgate-Palmolive", "Staples"),
    ("JPM", "JPMorgan Chase", "Financials"), ("BAC", "Bank of America", "Financials"), ("WFC", "Wells Fargo", "Financials"),
    ("GS", "Goldman Sachs", "Financials"), ("MS", "Morgan Stanley", "Financials"), ("C", "Citigroup", "Financials"),
    ("BLK", "BlackRock", "Financials"), ("SCHW", "Charles Schwab", "Financials"), ("AXP", "American Express", "Financials"),
    ("V", "Visa", "Financials"), ("MA", "Mastercard", "Financials"), ("PYPL", "PayPal", "Financials"),
    ("BRK-B", "Berkshire Hathaway", "Financials"), ("SPGI", "S&P Global", "Financials"),
    ("LLY", "Eli Lilly", "Health"), ("UNH", "UnitedHealth", "Health"), ("JNJ", "Johnson & Johnson", "Health"),
    ("ABBV", "AbbVie", "Health"), ("MRK", "Merck", "Health"), ("PFE", "Pfizer", "Health"),
    ("TMO", "Thermo Fisher", "Health"), ("ABT", "Abbott", "Health"), ("DHR", "Danaher", "Health"),
    ("AMGN", "Amgen", "Health"), ("ISRG", "Intuitive Surgical", "Health"), ("GILD", "Gilead", "Health"),
    ("BMY", "Bristol-Myers Squibb", "Health"), ("VRTX", "Vertex", "Health"),
    ("XOM", "Exxon Mobil", "Energy"), ("CVX", "Chevron", "Energy"), ("COP", "ConocoPhillips", "Energy"),
    ("SLB", "Schlumberger", "Energy"), ("EOG", "EOG Resources", "Energy"),
    ("CAT", "Caterpillar", "Industrials"), ("GE", "GE Aerospace", "Industrials"), ("HON", "Honeywell", "Industrials"),
    ("UNP", "Union Pacific", "Industrials"), ("UPS", "UPS", "Industrials"), ("RTX", "RTX", "Industrials"),
    ("LMT", "Lockheed Martin", "Industrials"), ("BA", "Boeing", "Industrials"), ("DE", "Deere", "Industrials"),
    ("ETN", "Eaton", "Industrials"), ("UBER", "Uber", "Industrials"),
    ("LIN", "Linde", "Materials"), ("FCX", "Freeport-McMoRan", "Materials"), ("NEM", "Newmont", "Materials"),
    ("NEE", "NextEra Energy", "Utilities"), ("DUK", "Duke Energy", "Utilities"), ("SO", "Southern Co", "Utilities"),
    ("PLD", "Prologis", "Real estate"), ("AMT", "American Tower", "Real estate"),
]
META = {t: {"name": n, "sector": s} for t, n, s in STOCKS}


def refresh(log=print, offline: bool = False) -> tuple[dict[str, pd.DataFrame], list[str]]:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "prices").mkdir(exist_ok=True)
    frames, errors = {}, []
    for n, (t, _, _) in enumerate(STOCKS, 1):
        f = DIR / "prices" / f"{t}.csv"
        try:
            if offline and f.exists():
                df = pd.read_csv(f, index_col="date", parse_dates=True)
            else:
                df = drop_incomplete_bar(fetch_yahoo(t, START, adjust=True))
                df.to_csv(f)
                time.sleep(0.3)
            frames[t] = df
        except Exception as e:
            if f.exists():
                frames[t] = pd.read_csv(f, index_col="date", parse_dates=True)
            errors.append(f"{t}: {e}")
        if n % 25 == 0:
            log(f"  stocks {n}/{len(STOCKS)}")
    return frames, errors


def panel(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    c = pd.DataFrame({t: df["close"] for t, df in frames.items()}).sort_index()
    v = pd.DataFrame({t: df["close"] * df["volume"].fillna(0) for t, df in frames.items()}).reindex(c.index)
    c = c.ffill(limit=5)
    r = c.pct_change(fill_method=None)
    vol126 = r.rolling(126, min_periods=100).std() * np.sqrt(252)
    p = {"close": c, "ret": r, "dvol": v.rolling(60, min_periods=40).mean(),
         "mom": ((c / c.shift(63) - 1) + (c / c.shift(126) - 1) + (c / c.shift(252) - 1)) / 3 / vol126,
         "sma200": c.rolling(200, min_periods=200).mean(), "bars": c.notna().cumsum()}
    return p


def rank_at(p: dict, t, prev: list[str] | None = None) -> pd.DataFrame:
    rows = []
    for s in p["close"].columns:
        close = p["close"].at[t, s]
        if pd.isna(close):
            continue
        why = []
        if p["bars"].at[t, s] < 260:
            why.append("under 1 year of history")
        sma, m, dv = p["sma200"].at[t, s], p["mom"].at[t, s], p["dvol"].at[t, s]
        if pd.isna(sma) or close <= sma:
            why.append("below 200-day average")
        if pd.isna(m) or m <= 0:
            why.append("momentum not positive")
        if pd.isna(dv) or dv < MIN_DVOL:
            why.append("not liquid enough")
        rows.append({"id": s, "sector": META.get(s, {}).get("sector", ""), "momentum": m, "price": close,
                     "sma200": sma, "eligible": not why, "why_not": "; ".join(why)})
    df = pd.DataFrame(rows).sort_values("momentum", ascending=False, na_position="last").reset_index(drop=True)
    df["rank"] = np.arange(1, len(df) + 1)
    elig = df[df["eligible"]].reset_index(drop=True)
    elig["erank"] = np.arange(1, len(elig) + 1)
    picked, per = [], {}
    for keep_pass in (True, False):
        for _, r in elig.iterrows():
            if len(picked) == TOP_N:
                break
            if r["id"] in picked or per.get(r["sector"], 0) >= PER_SECTOR:
                continue
            if keep_pass and not (prev and r["id"] in prev and r["erank"] <= BUFFER):
                continue
            picked.append(r["id"])
            per[r["sector"]] = per.get(r["sector"], 0) + 1
    df["selected"] = df["id"].isin(picked)
    df.loc[df["eligible"] & ~df["selected"], "why_not"] = "ranked lower, or sector already has 4"
    return df


def backtest(p: dict, start: str = "2011-01-01", cost: float = 0.002) -> dict:
    """Monthly rebalance, equal weight, Top-15 vs SPY-like equal-weight of the whole list.
    Survivorship: the list is today's big winners, so this flatters the result."""
    c = p["close"]
    idx = c.index[c.index >= start]
    month_ends = c.loc[idx].groupby(c.loc[idx].index.to_period("M")).tail(1).index
    w = pd.DataFrame(0.0, index=idx, columns=c.columns)
    prev, cur = None, pd.Series(0.0, index=c.columns)
    turn = pd.Series(0.0, index=idx)
    for t in idx:
        if t in month_ends:
            rk = rank_at(p, t, prev)
            pk = rk.loc[rk["selected"], "id"].tolist()
            new = pd.Series(0.0, index=c.columns)
            if pk:
                new[pk] = 1.0 / TOP_N          # unfilled slots stay in cash
            turn[t] = (new - cur).abs().sum()
            cur, prev = new, pk
        w.loc[t] = cur
    r = (w.shift(1) * p["ret"].loc[idx].fillna(0)).sum(axis=1) - turn.shift(1).fillna(0) * cost
    eq = p["ret"].loc[idx].mean(axis=1).fillna(0)
    spy_f = ROOT / "data" / "prices" / "SPY.csv"
    spy = None
    if spy_f.exists():
        spy = pd.read_csv(spy_f, index_col="date", parse_dates=True)["close"].reindex(idx).ffill().pct_change().fillna(0)
    def st(x):
        g = (1 + x).cumprod()
        yrs = len(x) / 252
        return {"cagr": float(g.iloc[-1] ** (1 / yrs) - 1), "maxdd": float((g / g.cummax() - 1).min()),
                "sharpe": float(x.mean() / x.std() * np.sqrt(252)) if x.std() else None}
    return {"start": str(idx[0].date()), "end": str(idx[-1].date()), "top15": st(r), "all_equal": st(eq), "spy": st(spy) if spy is not None else None,
            "trades_per_year": float(turn.sum() / (len(idx) / 252) * TOP_N / 2)}


def run(log=print, offline: bool = False, notify_fn=None) -> dict:
    t0 = time.time()
    log(f"stocks run: {len(STOCKS)} companies")
    frames, errors = refresh(log, offline)
    p = panel(frames)
    t = p["close"].index[-1]
    old = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    prev = [s["id"] for s in old.get("top", [])] if old.get("as_of") != str(t.date()) else old.get("prev_top", [])
    rk = rank_at(p, t, prev)
    c = p["close"]
    def ret(s, n):
        x = c[s].dropna()
        return float(x.iloc[-1] / x.iloc[-1 - n] - 1) if len(x) > n else None
    top = []
    for _, r in rk[rk["selected"]].iterrows():
        s = r["id"]
        hi = float(c[s].iloc[-252:].max())
        top.append({"id": s, "name": META[s]["name"], "sector": r["sector"], "rank": int(r["rank"]),
                    "momentum": float(r["momentum"]), "price": float(r["price"]), "stop": float(r["sma200"]),
                    "ret_1m": ret(s, 21), "ret_3m": ret(s, 63), "ret_12m": ret(s, 252),
                    "off_high": float(r["price"] / hi - 1), "new": bool(prev) and s not in prev})
    ids = [x["id"] for x in top]
    dropped = [s for s in prev if s not in ids]
    drop_info = []
    for s in dropped:
        row = rk[rk["id"] == s]
        drop_info.append({"id": s, "name": META.get(s, {}).get("name", s),
                          "why": row["why_not"].iloc[0] if len(row) else "no data"})
    bt = old.get("backtest") if old.get("backtest_date") == str(pd.Timestamp.now().date()) else None
    if bt is None:
        try:
            bt = backtest(p)
        except Exception as e:
            errors.append(f"backtest: {e}")
    state = {"generated_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds"), "as_of": str(t.date()),
             "prev_top": prev, "top": top, "dropped": drop_info,
             "ranking": [{"id": r["id"], "name": META.get(r["id"], {}).get("name", r["id"]), "sector": r["sector"],
                          "rank": int(r["rank"]), "momentum": None if pd.isna(r["momentum"]) else float(r["momentum"]),
                          "selected": bool(r["selected"]), "why_not": r["why_not"]} for _, r in rk.iterrows()],
             "backtest": bt, "backtest_date": str(pd.Timestamp.now().date()), "errors": errors,
             "duration_s": round(time.time() - t0, 1)}
    STATE.write_text(json.dumps(state, default=str), encoding="utf-8")
    row = pd.DataFrame([{"date": str(t.date()), "top": " ".join(ids)}])
    row.to_csv(HISTORY, mode="a", header=not HISTORY.exists(), index=False)
    log(f"stocks done in {state['duration_s']}s: {len(top)} picks, {sum(x['new'] for x in top)} new, "
        f"{len(dropped)} dropped, {len(errors)} error(s)")
    if notify_fn and prev and (any(x["new"] for x in top) or dropped):
        new = [x["id"] for x in top if x["new"]]
        msg = f"📈 <b>Top-15 stocks</b> ({t.date()} close)\n"
        if new:
            msg += "New in the list: " + ", ".join(new) + "\n"
        if dropped:
            msg += "Left the list: " + ", ".join(dropped) + "\n"
        msg += "List: " + " ".join(ids)
        notify_fn(msg)
    return state


def load() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"empty": True}
