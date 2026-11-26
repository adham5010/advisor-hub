"""Signal components. Each returns a Series in [-1, 1] computed ONLY from data
available at that day's close (no lookahead). +1 = bullish, -1 = bearish.

Parameters are the standard ones from the literature, deliberately NOT tuned on
gold history - tuning is how backtests lie.

  tsmom      Time-series momentum, blend of 1/3/6/12-month return signs
             (Moskowitz, Ooi & Pedersen 2012; Hurst, Ooi & Pedersen 2017).
  ma_trend   Price vs 50/200-day moving averages (classic trend filter).
  breakout   Donchian channel: long above 55-day high, exit below 20-day low
             (the original Turtle rules), mirrored for shorts.
  macro      Real-yield + dollar regime: gold's two main drivers. Rising real
             yields and a rising dollar = headwind.
  pullback   EXPERIMENTAL. RSI(2) dip-buy, only inside an uptrend. Weight 0 by
             default; it is tracked so it can earn a weight later.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------------- helpers
def rsi(close: pd.Series, n: int) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50)


def atr(df: pd.DataFrame, n: int = 20) -> pd.Series:
    prev = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(),
                    (df["low"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def realized_vol(close: pd.Series, n: int = 20) -> pd.Series:
    """Annualised volatility of daily returns."""
    return close.pct_change().rolling(n).std() * np.sqrt(252)


# ---------------------------------------------------------------- components
def tsmom(df: pd.DataFrame) -> pd.Series:
    c = df["close"]
    sig = sum(np.sign(c / c.shift(n) - 1) for n in (21, 63, 126, 252)) / 4
    return sig.fillna(0)


def ma_trend(df: pd.DataFrame) -> pd.Series:
    c = df["close"]
    ma50, ma200 = c.rolling(50).mean(), c.rolling(200).mean()
    s = 0.5 * np.sign(c - ma200) + 0.5 * np.sign(ma50 - ma200)
    return s.where(ma200.notna(), 0.0)


def breakout(df: pd.DataFrame, entry: int = 55, exit_: int = 20) -> pd.Series:
    c = df["close"].to_numpy()
    hi_e = df["high"].rolling(entry).max().shift(1).to_numpy()
    lo_e = df["low"].rolling(entry).min().shift(1).to_numpy()
    hi_x = df["high"].rolling(exit_).max().shift(1).to_numpy()
    lo_x = df["low"].rolling(exit_).min().shift(1).to_numpy()
    pos = np.zeros(len(c))
    state = 0.0
    for i in range(len(c)):
        if np.isnan(hi_e[i]):
            pos[i] = 0
            continue
        if state == 0:
            if c[i] > hi_e[i]:
                state = 1.0
            elif c[i] < lo_e[i]:
                state = -1.0
        elif state == 1 and c[i] < lo_x[i]:
            state = 0.0
        elif state == -1 and c[i] > hi_x[i]:
            state = 0.0
        pos[i] = state
    return pd.Series(pos, index=df.index)


def macro(df: pd.DataFrame, lookback: int = 20) -> pd.Series:
    if "real_yield" not in df or df["real_yield"].isna().all():
        return pd.Series(0.0, index=df.index)
    d_ry = df["real_yield"] - df["real_yield"].shift(lookback)   # in % points
    d_usd = df["usd"] / df["usd"].shift(lookback) - 1
    # ignore tiny moves: 10bp in real yield, 0.5% in the dollar
    s_ry = -np.sign(d_ry).where(d_ry.abs() > 0.10, 0)
    s_usd = -np.sign(d_usd).where(d_usd.abs() > 0.005, 0)
    return (0.5 * s_ry + 0.5 * s_usd).fillna(0)


def pullback(df: pd.DataFrame) -> pd.Series:
    c = df["close"]
    r2 = rsi(c, 2)
    up = c > c.rolling(200).mean()
    ma5 = c.rolling(5).mean()
    c_arr, r_arr, up_arr, m_arr = c.to_numpy(), r2.to_numpy(), up.to_numpy(), ma5.to_numpy()
    pos = np.zeros(len(c))
    state = 0.0
    for i in range(len(c)):
        if state == 0 and up_arr[i] and r_arr[i] < 10:
            state = 1.0
        elif state == 1 and (c_arr[i] > m_arr[i] or not up_arr[i]):
            state = 0.0
        pos[i] = state
    return pd.Series(pos, index=df.index)


COMPONENTS = {
    "tsmom": tsmom,
    "ma_trend": ma_trend,
    "breakout": breakout,
    "macro": macro,
    "pullback": pullback,
}


def compute_signals(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Return frame with each component, the blended score and the target exposure."""
    out = pd.DataFrame(index=df.index)
    for name, fn in COMPONENTS.items():
        out[name] = fn(df)

    w = cfg["weights"]
    total = sum(abs(v) for v in w.values()) or 1.0
    out["score"] = sum(out[k] * v for k, v in w.items()) / total

    # Volatility targeting: size so the position runs at ~target_vol per year.
    # Never above max_exposure (1.0 = no leverage). This is the single most
    # important protection against a repeat of "lost 50% in an hour".
    vol = realized_vol(df["close"], 20)
    scale = (cfg["target_vol"] / vol).clip(upper=1.0).fillna(0)
    expo = out["score"] * scale
    if cfg.get("long_only", True):
        expo = expo.clip(lower=0)
    # dead-band: ignore weak scores so it doesn't churn on noise
    expo = expo.where(out["score"].abs() >= cfg.get("min_score", 0.25), 0)
    out["exposure"] = expo.clip(-cfg["max_exposure"], cfg["max_exposure"])
    out["vol20"] = vol
    out["atr20"] = atr(df, 20)
    return out
