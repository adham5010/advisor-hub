"""Market data, all from free sources.

Instrument sources (config.json -> instruments[].source):
  yahoo       Yahoo Finance daily bars for `symbol` (US ETFs, DFM .AE, EGX .CA ...). No key.
  yahoo_fx    `symbol` priced in another currency: bars x daily `fx` rate.
              e.g. gold in Egyptian pounds = GC=F x EGP=X. No key.
  twelvedata  Twelve Data daily bars. Free key in env TWELVEDATA_API_KEY.

Macro (FRED, no key): DFII10 10y real yield, DTWEXBGS broad dollar - used by
the macro component, which only makes sense for gold.

Cash rate (what money earns while the advisor is out), config.json -> cash:
  {"source": "fred", "series": "DTB3"}                     US T-bill (USD, and AED via the peg)
  {"source": "schedule", "rates": [["2016-11-03", 14.75], ...]}  step schedule, e.g. CBE rate
"""
from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data"

# Yahoo rejects default client UAs; FRED rejects browser-looking ones.
YAHOO_HEADERS = {"User-Agent": "Mozilla/5.0"}


def _get(url: str, params: dict | None = None, headers: dict | None = None,
         retries: int = 4) -> requests.Response:
    last = None
    for i in range(retries):
        try:
            r = requests.get(url, params=params, headers=headers or {}, timeout=30)
            if r.status_code == 429:
                last = RuntimeError(f"rate limited by {url}")
                time.sleep(3 * (i + 1))
                continue
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last}")


# ---------------------------------------------------------------- price sources
def fetch_yahoo(symbol: str, start: str = "2000-01-01", adjust: bool = False) -> pd.DataFrame:
    """adjust=True scales OHLC by Yahoo's dividend/split-adjusted close, so returns
    include dividends (important for income ETFs like SPY or Shariah income funds)."""
    p1 = int(pd.Timestamp(start, tz="UTC").timestamp())
    p2 = int(time.time()) + 86400
    js = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
              {"period1": p1, "period2": p2, "interval": "1d"}, YAHOO_HEADERS).json()
    res = js["chart"]["result"]
    if not res:
        raise RuntimeError(f"Yahoo has no data for {symbol}")
    res = res[0]
    q = res["indicators"]["quote"][0]
    # Yahoo timestamps are the session open in UTC; convert to the exchange's
    # local calendar date so e.g. a Dubai session is dated correctly.
    tz = res["meta"].get("exchangeTimezoneName", "UTC")
    idx = pd.to_datetime(res["timestamp"], unit="s", utc=True).tz_convert(tz).tz_localize(None).normalize()
    df = pd.DataFrame({"open": q["open"], "high": q["high"], "low": q["low"],
                       "close": q["close"], "volume": q.get("volume")}, index=idx)
    adj = res["indicators"].get("adjclose")
    if adjust and adj and adj[0].get("adjclose"):
        f = pd.Series(adj[0]["adjclose"], index=idx) / df["close"]
        f = f.fillna(1.0)
        for c in ("open", "high", "low", "close"):
            df[c] = df[c] * f
    df.index.name = "date"
    return _clean(df)


def fetch_twelvedata(symbol: str, outputsize: int = 5000) -> pd.DataFrame:
    key = os.environ.get("TWELVEDATA_API_KEY")
    if not key:
        raise RuntimeError("Set TWELVEDATA_API_KEY (free key from twelvedata.com).")
    js = _get("https://api.twelvedata.com/time_series", {
        "symbol": symbol, "interval": "1day", "outputsize": outputsize, "apikey": key}).json()
    if js.get("status") == "error":
        raise RuntimeError(f"Twelve Data error: {js.get('message')}")
    df = pd.DataFrame(js["values"])
    df["date"] = pd.to_datetime(df["datetime"]).dt.normalize()
    cols = [c for c in ("open", "high", "low", "close", "volume") if c in df]
    df = df.set_index("date")[cols].astype(float)
    return _clean(df)


def fetch_yahoo_fx(symbol: str, fx: str, start: str) -> pd.DataFrame:
    """Price `symbol` in another currency using a daily FX close (forward-filled)."""
    px = fetch_yahoo(symbol, start)
    rate = fetch_yahoo(fx, start)["close"]
    rate = rate.reindex(px.index.union(rate.index)).ffill().reindex(px.index)
    out = px[["open", "high", "low", "close"]].mul(rate, axis=0)
    out["volume"] = px.get("volume")
    out["fx"] = rate
    return _clean(out.dropna(subset=["close"]))


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df = df.dropna(subset=["close"])
    for c in ("open", "high", "low"):
        df[c] = df[c].fillna(df["close"])
    return df[df["close"] > 0]


# ---------------------------------------------------------------- macro & cash
_FRED: dict[str, pd.Series] = {}


def fetch_fred(series_id: str) -> pd.Series:
    if series_id not in _FRED:
        txt = _get("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": series_id}).text
        s = pd.read_csv(io.StringIO(txt))
        s.columns = ["date", series_id]
        s["date"] = pd.to_datetime(s["date"])
        s[series_id] = pd.to_numeric(s[series_id], errors="coerce")
        _FRED[series_id] = s.set_index("date")[series_id].dropna()
    return _FRED[series_id]


def _align(s: pd.Series, index: pd.DatetimeIndex, lag: int) -> pd.Series:
    return s.reindex(index.union(s.index)).ffill().reindex(index).shift(lag)


def cash_rate(cfg: dict, index: pd.DatetimeIndex) -> pd.Series:
    """Annual % rate that idle cash earns, aligned to the price calendar."""
    c = cfg.get("cash", {"source": "fred", "series": "DTB3"})
    if c["source"] == "fred":
        return _align(fetch_fred(c["series"]), index, 1)
    if c["source"] == "schedule":
        s = pd.Series({pd.Timestamp(d): float(r) for d, r in c["rates"]}).sort_index()
        return _align(s, index, 0)
    return pd.Series(float(c.get("rate", 0.0)), index=index)


# ---------------------------------------------------------------- data quality
def quality(df: pd.DataFrame, lookback: int = 500, big_move: float = 0.12) -> dict:
    """Flags feeds that are too gappy or illiquid to trust. A flagged instrument
    can still be watched, but it can never pass the trust checks."""
    d = df.iloc[-lookback:]
    gaps = d.index.to_series().diff().dt.days
    max_gap = int(gaps.max()) if len(gaps) > 1 else 0
    zero_vol = float((d["volume"].fillna(0) == 0).mean()) if "volume" in d and d["volume"].notna().any() else None
    big_moves = int((d["close"].pct_change().abs() > big_move).sum())
    flags = []
    if max_gap > 10:
        flags.append(f"price history has a {max_gap}-day gap in the last 2 years")
    if zero_vol is not None and zero_vol > 0.25:
        flags.append(f"{zero_vol:.0%} of recent days had zero trading volume (illiquid)")
    if big_moves > 3:
        flags.append(f"{big_moves} single-day moves over {big_move:.0%} (likely bad prints or very thin trading)")
    return {"ok": not flags, "flags": flags, "max_gap_days": max_gap, "zero_volume_share": zero_vol}


# ---------------------------------------------------------------- live bar handling
def drop_incomplete_bar(df: pd.DataFrame, tz: str = "America/New_York", close_hm: str = "17:15",
                        now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Drop today's bar until the market's session has closed (local time)."""
    now = now or pd.Timestamp.now(tz=tz)
    now = now.tz_convert(tz)
    today = now.tz_localize(None).normalize()
    h, m = (int(x) for x in close_hm.split(":"))
    if len(df) and df.index[-1] >= today and (now.hour, now.minute) < (h, m):
        return df[df.index < today]
    return df


def market_hours(inst: dict) -> tuple[str, str]:
    """(timezone, close time) after which today's daily bar is final."""
    if inst.get("tz"):
        return inst["tz"], inst.get("close_time", "17:15")
    if inst.get("category") == "Crypto":
        return "UTC", "23:59"
    if str(inst.get("symbol", "")).endswith(".AE"):
        return "Asia/Dubai", "15:15"
    return "America/New_York", "16:30"


def live_file(inst_id: str) -> Path:
    (CACHE_DIR / "live").mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / "live" / f"{inst_id}.json"


def live_price(inst_id: str) -> dict | None:
    f = live_file(inst_id)
    return json.loads(f.read_text()) if f.exists() else None


# ---------------------------------------------------------------- assembly
def load_instrument(inst: dict, cfg: dict, refresh: bool = True) -> pd.DataFrame:
    """Daily OHLC (+ macro + cash_rate) for one instrument, cached to data/."""
    CACHE_DIR.mkdir(exist_ok=True)
    (CACHE_DIR / "prices").mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / "prices" / f"{inst['id']}.csv"
    if not refresh and cache.exists():
        return pd.read_csv(cache, index_col="date", parse_dates=True)

    start = inst.get("history_start", cfg.get("history_start", "2000-01-01"))
    try:
        src = inst["source"]
        if src == "yahoo":
            px = fetch_yahoo(inst["symbol"], start, adjust=inst.get("adjust_dividends", True))
        elif src == "yahoo_fx":
            px = fetch_yahoo_fx(inst["symbol"], inst["fx"], start)
        elif src == "twelvedata":
            px = fetch_twelvedata(inst["symbol"])
        else:
            raise ValueError(f"unknown source {src}")
        macro_on = inst.get("weights", cfg["weights"]).get("macro", 0) != 0
        ry = fetch_fred("DFII10") if macro_on else None
        usd = fetch_fred("DTWEXBGS") if macro_on else None
    except Exception:
        if cache.exists():
            print(f"WARNING: live fetch failed for {inst['id']}, using cached data.")
            return pd.read_csv(cache, index_col="date", parse_dates=True)
        raise

    LIVE = {"date": str(px.index[-1].date()), "price": float(px["close"].iloc[-1]),
            "fetched_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds")}
    live_file(inst["id"]).write_text(json.dumps(LIVE))

    tz, close = market_hours(inst)
    df = drop_incomplete_bar(px.copy(), tz, close)
    if macro_on:
        df["real_yield"] = _align(ry, df.index, 1)      # DFII10 published next business day
        df["usd"] = _align(usd, df.index, 6)            # broad dollar index published weekly
    df["cash_rate"] = cash_rate(inst if "cash" in inst else cfg, df.index)
    df.to_csv(cache)
    return df
