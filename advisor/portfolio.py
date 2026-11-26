"""Weekly Top-10 rotation: rank every eligible instrument, hold the 10 strongest.

Method (relative strength + trend filter, the most-studied rotation approach):
  1. Momentum score = average of 3/6/12-month returns divided by 6-month volatility
     (risk-adjusted, so a calm steady riser beats a wild one with the same return).
  2. Eligible only if: the instrument's own trend advice is positive (score >= min_score),
     price above its 200-day average, clean data feed, enough liquidity, >= 1 year history.
  3. Diversify: at most `max_per_category` per category (e.g. 3 US sectors), 1 crypto.
  4. Weights: inverse volatility, capped per position, then scaled so the whole
     portfolio runs at ~target_vol a year. Never above 100% invested (no leverage).
     Whatever is not invested sits in cash earning the T-bill rate.
  5. Rebalance monthly (last trading day). A holding is kept while it stays eligible and
     inside the top `buffer_rank`, so names hovering around 10th don't churn.
     Fewer than 10 eligible -> the rest stays in cash.

No lookahead: ranks at close t use data up to t; weights earn returns from t+1.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .backtest import stats
from .data import quality
from .strategies import compute_signals


def build_panel(frames: dict[str, pd.DataFrame], meta: dict[str, dict], cfg: dict,
                calendar: str = "SPY") -> dict[str, pd.DataFrame]:
    """Align all rankable instruments on one trading calendar (US market days)."""
    cal = frames[calendar].index
    closes, dvol, score, ok = {}, {}, {}, {}
    for i, df in frames.items():
        if meta[i].get("kind") != "rank":
            continue
        sig = compute_signals(df, cfg)
        closes[i] = df["close"].reindex(cal, method="ffill", limit=5)
        dvol[i] = (df["close"] * df.get("volume", pd.Series(0, index=df.index)).fillna(0)).rolling(60).mean() \
            .reindex(cal, method="ffill", limit=5)
        score[i] = sig["score"].reindex(cal, method="ffill", limit=5)
        big = 0.25 if meta[i].get("category") == "Crypto" else 0.12
        ok[i] = quality(df, big_move=big)["ok"]
    p = {"close": pd.DataFrame(closes), "dvol": pd.DataFrame(dvol), "score": pd.DataFrame(score)}
    p["ok"] = pd.Series(ok)
    p["cash_rate"] = frames[calendar]["cash_rate"].reindex(cal).ffill().fillna(0)
    rets = p["close"].pct_change(fill_method=None)
    p["ret"] = rets
    p["vol126"] = rets.rolling(126, min_periods=100).std() * np.sqrt(252)
    p["vol63"] = rets.rolling(63, min_periods=50).std() * np.sqrt(252)
    c = p["close"]
    p["mom"] = ((c / c.shift(63) - 1) + (c / c.shift(126) - 1) + (c / c.shift(252) - 1)) / 3 / p["vol126"]
    p["sma200"] = c.rolling(200, min_periods=200).mean()
    p["bars"] = c.notna().cumsum()
    return p


def rank_at(p: dict, t, meta: dict, cfg: dict, holding: list[str] | None = None) -> pd.DataFrame:
    """Full ranking table at date t (one row per instrument), best first.
    `holding`: current positions; with a buffer, a holding is kept while it stays
    eligible and ranks within the top `buffer_rank` (cuts needless turnover)."""
    c = cfg["portfolio"]
    rows = []
    for i in p["close"].columns:
        close = p["close"].at[t, i]
        if pd.isna(close):
            continue
        cat = meta[i].get("category", "")
        reasons = []
        if p["bars"].at[t, i] < 260:
            reasons.append("under 1 year of history")
        if not bool(p["ok"].get(i, True)):
            reasons.append("dirty data feed")
        if cat not in ("Crypto",) and (pd.isna(p["dvol"].at[t, i]) or p["dvol"].at[t, i] < c["min_dollar_volume"]):
            reasons.append("too illiquid")
        sc = p["score"].at[t, i]
        if pd.isna(sc) or sc < cfg["min_score"]:
            reasons.append("trend not positive")
        sma = p["sma200"].at[t, i]
        if pd.isna(sma) or close <= sma:
            reasons.append("below 200-day average")
        m = p["mom"].at[t, i]
        if pd.isna(m):
            reasons.append("not enough data for momentum")
        rows.append({"id": i, "category": cat, "momentum": m, "trend_score": sc,
                     "vol": p["vol63"].at[t, i], "eligible": not reasons, "why_not": "; ".join(reasons)})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.sort_values("momentum", ascending=False, na_position="last").reset_index(drop=True)
    df["rank"] = np.arange(1, len(df) + 1)

    picked, per_cat = [], {}
    buf = c.get("buffer_rank", c["top_n"])
    elig = df[df["eligible"]].reset_index(drop=True)
    elig["erank"] = np.arange(1, len(elig) + 1)
    for _, r in elig.iterrows():        # 1) keep current holdings still inside the buffer
        if holding and r["id"] in holding and r["erank"] <= buf and len(picked) < c["top_n"]:
            cap = 1 if r["category"] == "Crypto" else c["max_per_category"]
            if per_cat.get(r["category"], 0) < cap:
                picked.append(r["id"])
                per_cat[r["category"]] = per_cat.get(r["category"], 0) + 1
    for _, r in elig.iterrows():        # 2) fill remaining slots with the best new names
        if len(picked) == c["top_n"]:
            break
        if r["id"] in picked:
            continue
        cap = 1 if r["category"] == "Crypto" else c["max_per_category"]
        if per_cat.get(r["category"], 0) >= cap:
            continue
        picked.append(r["id"])
        per_cat[r["category"]] = per_cat.get(r["category"], 0) + 1
    df["selected"] = df["id"].isin(picked)
    df.loc[df["eligible"] & ~df["selected"], "why_not"] = "ranked lower, or category already full"
    return df


def weights_for(p: dict, t, picked: list[str], cfg: dict) -> pd.Series:
    """Inverse-vol weights, per-position cap, scaled to the portfolio vol target."""
    c = cfg["portfolio"]
    if not picked:
        return pd.Series(dtype=float)
    vol = p["vol63"].loc[t, picked].replace(0, np.nan).fillna(p["vol63"].loc[t, picked].median())
    w = (1 / vol) / (1 / vol).sum()
    for _ in range(10):                       # cap each position, redistribute the excess
        over = w > c["max_weight"]
        if not over.any():
            break
        excess = (w[over] - c["max_weight"]).sum()
        w[over] = c["max_weight"]
        w[~over] += excess * w[~over] / w[~over].sum()
    hist = p["ret"].loc[:t, picked].iloc[-126:].fillna(0)
    pvol = float(np.sqrt(w.values @ hist.cov().values @ w.values) * np.sqrt(252)) if len(hist) > 20 else np.nan
    scale = min(1.0, c["target_vol"] / pvol) if pvol and pvol > 0 else 1.0
    # selected fewer than top_n -> each name keeps only its 1/top_n share at most
    scale *= min(1.0, len(picked) / c["top_n"]) if c.get("scale_by_count", True) else 1.0
    return (w * scale).clip(upper=c["max_weight"])


def rebalance_dates(index: pd.DatetimeIndex, freq: str = "monthly") -> pd.DatetimeIndex:
    """Last trading day of every month (default) or week."""
    s = pd.Series(index, index=index)
    per = index.to_period("M") if freq == "monthly" else index.to_period("W-FRI")
    return pd.DatetimeIndex(s.groupby(per).last().values)


def target_weights(p: dict, meta: dict, cfg: dict, start=None) -> pd.DataFrame:
    """Weekly target weights through history (for the backtest), held between rebalances."""
    idx = p["close"].index
    rdates = [d for d in rebalance_dates(idx, cfg["portfolio"].get("rebalance", "monthly"))
              if start is None or d >= pd.Timestamp(start)]
    W = pd.DataFrame(0.0, index=idx, columns=p["close"].columns)
    cur = pd.Series(0.0, index=p["close"].columns)
    rset = set(rdates)
    first = rdates[0] if rdates else None
    for t in idx:
        if first is None or t < first:
            continue
        if t in rset:
            held_now = cur[cur > 0].index.tolist()
            r = rank_at(p, t, meta, cfg, holding=held_now)
            picked = r.loc[r["selected"], "id"].tolist() if not r.empty else []
            cur = pd.Series(0.0, index=p["close"].columns)
            w = weights_for(p, t, picked, cfg)
            cur[w.index] = w.values
        W.loc[t] = cur.values
    return W


def run_backtest(p: dict, W: pd.DataFrame, cost_bps: float) -> pd.DataFrame:
    held = W.shift(1).fillna(0)                                  # decided at close t, earns t+1
    r = p["ret"].fillna(0)
    gross = (held * r).sum(axis=1)
    cash = (1 - held.sum(axis=1)).clip(lower=0) * p["cash_rate"] / 100 / 252
    turnover = W.diff().abs().sum(axis=1).fillna(W.abs().sum(axis=1))
    cost = (turnover * cost_bps / 1e4).shift(1).fillna(0)
    out = pd.DataFrame({"ret": gross + cash - cost, "invested": held.sum(axis=1),
                        "turnover": turnover, "n_held": (held > 0).sum(axis=1)})
    out["equity"] = (1 + out["ret"]).cumprod()
    return out


def benchmarks(p: dict) -> pd.DataFrame:
    r = p["ret"]
    out = pd.DataFrame(index=r.index)
    out["SPY"] = r["SPY"].fillna(0)
    if "IEF" in r:
        out["60/40 SPY/IEF"] = 0.6 * r["SPY"].fillna(0) + 0.4 * r["IEF"].fillna(0)
    out["Equal-weight universe"] = r.mean(axis=1, skipna=True).fillna(0)
    return out


def summarize(bt: pd.DataFrame, bm: pd.DataFrame, oos: str) -> dict:
    res = {"strategy": {"full": stats(bt["ret"]), "oos": stats(bt.loc[oos:, "ret"])}}
    for k in bm:
        res[k] = {"full": stats(bm[k].loc[bt.index]), "oos": stats(bm[k].loc[oos:])}
    years = bt.groupby(bt.index.year).agg(strategy=("ret", lambda x: (1 + x).prod() - 1),
                                          invested=("invested", "mean"), held=("n_held", "mean"))
    years["SPY"] = bm["SPY"].loc[bt.index].groupby(bt.index.year).apply(lambda x: (1 + x).prod() - 1)
    res["yearly"] = years
    res["turnover_per_year"] = float(bt["turnover"].sum() / (len(bt) / 252))
    return res
