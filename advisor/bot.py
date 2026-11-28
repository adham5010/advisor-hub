"""eToro fast-bot plan tracker (design: etoro-trading-bot-plan, 26 Nov 2026).

This module never trades and never talks to a broker. It shows:
  - which stage the plan is in, and each stage's pass criteria,
  - the hard risk rules,
  - the owner's Stage-0 checklist (ticked from the dashboard),
  - a live cost check: how often BTC/ETH candles actually move enough to beat
    eToro's fees (the plan's cost filter), measured on real Yahoo data.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .data import YAHOO_HEADERS

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "data" / "bot"
STATE = DIR / "state.json"
FEAS = DIR / "feasibility.json"

DEFAULTS = {"mode": "demo", "capital_aed": 500, "usd_rate": 3.6725, "crypto_fee_side": 0.01, "stock_fee_usd": 1.0,
            "fee_safety_margin": 2, "cost_multiple": 3, "risk_per_trade": 0.005, "daily_loss": 0.02,
            "max_drawdown": 0.10, "min_trade_usd": 10, "instruments": ["BTC-USD", "ETH-USD"]}

CHECKLIST = [
    ("kyc", "eToro account opened and verified (KYC)"),
    ("api_visible", "Settings → Trading → API Key Management is visible (else join the API waitlist)"),
    ("demo_key", "Demo API key created: trade permission only, no withdrawal, locked to one IP"),
    ("start", "Owner says \"start\" for Stage 1 (historical backtest)"),
]

STAGES = [
    {"n": 0, "name": "Account setup", "time": "this week", "who": "You",
     "pass": "Checklist above complete. Without the API, Stage 1 still works; only Stage 2+ needs it."},
    {"n": 1, "name": "Historical backtest", "time": "~4 weeks (a 1-day check first)", "who": "Claude on your PC",
     "pass": "≥ 200 trades · net profit after 2× eToro fees · profit factor > 1.3 · max drawdown < 15% · "
             "also on a walk-forward period the code never saw"},
    {"n": 2, "name": "Live paper on eToro Demo", "time": "4–8 weeks", "who": "Bot (Demo key)",
     "pass": "Demo results close to the backtest, profit after simulated real fees"},
    {"n": 3, "name": "Real 500 AED", "time": "~4 weeks", "who": "Bot (Real key) - only with your explicit OK",
     "pass": "$10 trades, same 2% daily / 10% total limits, results close to Demo"},
    {"n": 4, "name": "Gradual scale-up", "time": "after success", "who": "You decide",
     "pass": "Increase size step by step; if live drifts from Demo, go back one stage"},
]


def cfg_bot(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("bot") or {})}


def load_state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"checklist": {}}


def set_check(key: str, value: bool) -> dict:
    if key not in dict(CHECKLIST):
        raise KeyError(key)
    s = load_state()
    s.setdefault("checklist", {})[key] = {"done": bool(value), "at": pd.Timestamp.now("UTC").isoformat(timespec="seconds")}
    DIR.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s), encoding="utf-8")
    return s


def stage(s: dict) -> int:
    c = s.get("checklist", {})
    done = lambda k: c.get(k, {}).get("done")
    if not done("start"):
        return 0
    return int(s.get("stage", 1))


def _candles(symbol: str, interval: str, rng: str) -> pd.DataFrame:
    js = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                      params={"interval": interval, "range": rng}, headers=YAHOO_HEADERS, timeout=30).json()
    res = js["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({"open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"]},
                      index=pd.to_datetime(res["timestamp"], unit="s", utc=True)).dropna()
    return df[df["open"] > 0]


def feasibility(cfg: dict, max_age_h: float = 12) -> dict:
    """Share of candles whose open->close move is big enough to clear the cost filter.
    This is an upper bound: it counts every big move, even ones no signal could have predicted."""
    if FEAS.exists():
        old = json.loads(FEAS.read_text(encoding="utf-8"))
        if (pd.Timestamp.now("UTC") - pd.Timestamp(old["generated_utc"])).total_seconds() < max_age_h * 3600:
            return old
    b = cfg_bot(cfg)
    rt = 2 * b["crypto_fee_side"]
    need_plain = rt * b["cost_multiple"]                    # plan's filter with real fees
    need = need_plain * b["fee_safety_margin"]              # Stage-1 rule: fees x2
    out = {"generated_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds"), "round_trip": rt,
           "need": need, "need_plain": need_plain, "rows": []}
    for sym in b["instruments"]:
        for iv, rng, label in (("5m", "60d", "5-minute"), ("1h", "730d", "1-hour"), ("1d", "2y", "1-day")):
            try:
                d = _candles(sym, iv, rng)
                mv = (d["close"] / d["open"] - 1).abs()
                out["rows"].append({"symbol": sym, "candle": label, "n": int(len(mv)),
                                    "median_move": float(mv.median()), "p99_move": float(mv.quantile(0.99)),
                                    "share_need": float((mv >= need).mean()), "share_plain": float((mv >= need_plain).mean()),
                                    "share_cost": float((mv >= rt).mean())})
            except Exception as e:
                out["rows"].append({"symbol": sym, "candle": label, "error": str(e)})
    DIR.mkdir(parents=True, exist_ok=True)
    FEAS.write_text(json.dumps(out), encoding="utf-8")
    return out


def summary(cfg: dict) -> dict:
    b, s = cfg_bot(cfg), load_state()
    cap_usd = b["capital_aed"] / b["usd_rate"]
    st = stage(s)
    try:
        feas = feasibility(cfg)
    except Exception as e:
        feas = {"error": str(e)}
    return {
        "stage": st, "stages": STAGES, "mode": b["mode"],
        "checklist": [{"key": k, "text": t, **s.get("checklist", {}).get(k, {"done": False})} for k, t in CHECKLIST],
        "money": {"capital_aed": b["capital_aed"], "capital_usd": cap_usd,
                  "risk_per_trade_usd": cap_usd * b["risk_per_trade"], "daily_loss_usd": cap_usd * b["daily_loss"],
                  "max_dd_usd": cap_usd * b["max_drawdown"], "min_trade_usd": b["min_trade_usd"],
                  "stock_fee_pct_on_min": b["stock_fee_usd"] / b["min_trade_usd"]},
        "rules": [
            ["Risk per trade", f"≤ {b['risk_per_trade']:.1%} of capital if the stop is hit"],
            ["Daily loss limit", f"{b['daily_loss']:.0%} → close everything, stop for the day (provisional)"],
            ["Total drawdown halt", f"{b['max_drawdown']:.0%} from peak → stop fully, wait for you (provisional)"],
            ["Leverage", "Not allowed in version 1"],
            ["Stop loss", "A real order at eToro with every trade, not only in bot code"],
            ["API keys", "Separate Demo and Real keys · trade only, no withdrawal · locked to one IP · kept in secrets.env"],
            ["Kill switch", "Telegram command closes all positions and stops the bot"],
            ["Cost filter", f"Enter only if the expected move > {b['cost_multiple']}× the round-trip cost"],
        ],
        "feasibility": feas,
    }
