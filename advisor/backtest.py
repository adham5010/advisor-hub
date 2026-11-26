"""Cost-aware backtest. Decisions use the close of day t; the position is held
from close t to close t+1. Every change in position pays costs.

Reported honestly: full period, out-of-sample (after the split date), per year,
and against simple buy-and-hold.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def apply_band(target: pd.Series, band: float) -> pd.Series:
    """Only trade when the target moves more than `band` from the current position,
    or goes to/from zero. Stops tiny daily rebalances from bleeding fees."""
    t = target.to_numpy()
    pos = np.zeros(len(t))
    cur = 0.0
    for i, x in enumerate(t):
        if np.isnan(x):
            x = 0.0
        if (x == 0) != (cur == 0) or abs(x - cur) > band:
            cur = x
        pos[i] = cur
    return pd.Series(pos, index=target.index)


def run(df: pd.DataFrame, exposure: pd.Series, cost_bps: float, band: float) -> pd.DataFrame:
    pos = apply_band(exposure, band)
    ret = df["close"].pct_change().fillna(0)
    held = pos.shift(1).fillna(0)                      # yesterday's decision earns today's return
    turnover = pos.diff().abs().fillna(pos.abs())
    cost = turnover * cost_bps / 1e4
    # idle cash (1 - |position|) earns the T-bill rate, as it would in a money-market fund
    cash_rate = (df["cash_rate"].fillna(0) / 100 / 252) if "cash_rate" in df else 0.0
    strat = held * ret + (1 - held.abs()) * cash_rate - cost.shift(1).fillna(0)
    return pd.DataFrame({
        "position": pos, "ret": ret, "strategy": strat,
        "equity": (1 + strat).cumprod(), "buyhold": (1 + ret).cumprod(),
        "turnover": turnover,
    })


def stats(r: pd.Series, pos: pd.Series | None = None, turnover: pd.Series | None = None) -> dict:
    r = r.dropna()
    if len(r) < 2:
        return {}
    eq = (1 + r).cumprod()
    years = len(r) / 252
    cagr = eq.iloc[-1] ** (1 / years) - 1 if years > 0 else np.nan
    vol = r.std() * np.sqrt(252)
    sharpe = (r.mean() * 252) / vol if vol > 0 else np.nan
    dd = (eq / eq.cummax() - 1).min()
    out = {
        "CAGR": cagr, "Vol": vol, "Sharpe": sharpe, "MaxDD": dd,
        "WorstDay": r.min(), "Calmar": cagr / abs(dd) if dd < 0 else np.nan,
    }
    if pos is not None:
        p = pos.loc[r.index]
        out["InMarket"] = (p != 0).mean()
    if turnover is not None:
        out["TradesPerYear"] = (turnover.loc[r.index] > 0).sum() / years
    return out


def report(df: pd.DataFrame, sig: pd.DataFrame, cfg: dict) -> dict:
    bt = run(df, sig["exposure"], cfg["cost_bps"], cfg["rebalance_band"])
    # skip warm-up (first 252 days have incomplete indicators)
    bt = bt.iloc[252:]
    split = max(pd.Timestamp(cfg["oos_start"]), bt.index[0]) if len(bt) else pd.Timestamp(cfg["oos_start"])
    res = {
        "period": (bt.index[0].date(), bt.index[-1].date()),
        "full": stats(bt["strategy"], bt["position"], bt["turnover"]),
        "full_bh": stats(bt["ret"]),
        "oos": stats(bt.loc[split:, "strategy"], bt["position"], bt["turnover"]),
        "oos_bh": stats(bt.loc[split:, "ret"]),
    }
    yearly = bt.groupby(bt.index.year).agg(
        strategy=("strategy", lambda x: (1 + x).prod() - 1),
        buyhold=("ret", lambda x: (1 + x).prod() - 1),
        avg_exposure=("position", "mean"),
    )
    res["yearly"] = yearly

    # each component on its own (vol-targeted, long-only same as live) so we
    # can see which ones actually carry their weight
    comp = {}
    if bt.empty:
        res["components"] = comp
        res["bt"] = bt
        return res
    from .strategies import realized_vol
    scale = (cfg["target_vol"] / realized_vol(df["close"], 20)).clip(upper=1).fillna(0)
    for name in ("tsmom", "ma_trend", "breakout", "macro", "pullback"):
        e = sig[name] * scale
        if cfg.get("long_only", True):
            e = e.clip(lower=0)
        if cfg["weights"].get(name, 0) == 0 and name == "macro" and "real_yield" not in df:
            continue
        b = run(df, e, cfg["cost_bps"], cfg["rebalance_band"]).iloc[252:]
        comp[name] = {"full": stats(b["strategy"]), "oos": stats(b.loc[split:, "strategy"])}
    res["components"] = comp
    res["bt"] = bt
    return res


def fmt_stats(d: dict) -> str:
    if not d:
        return "n/a"
    parts = []
    for k, v in d.items():
        if k in ("Sharpe", "Calmar", "TradesPerYear"):
            parts.append(f"{k} {v:.2f}")
        else:
            parts.append(f"{k} {v:+.1%}" if k in ("CAGR", "MaxDD", "WorstDay") else f"{k} {v:.1%}")
    return " | ".join(parts)
