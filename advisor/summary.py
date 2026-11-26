"""Compact machine-readable summary (reports/latest.json) for the advisor hub:
today's advice, trust status and the live paper account for every instrument."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from . import advisor, pnl
from .data import live_price, quality


def _clean(x):
    """JSON-safe: NaN/inf -> None, numpy -> python."""
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if hasattr(x, "item"):
        x = x.item()
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return x


def instrument_summary(ic: dict, df: pd.DataFrame, sig: pd.DataFrame) -> dict:
    j = advisor.journal_path(ic["id"])
    adv = advisor.advise(df, sig, ic)
    card = advisor.scorecard(df, sig, ic, j)
    live = pnl.live_view(df, sig, ic, j)
    lv = live.get("live") or {}
    q = quality(df, big_move=advisor.big_move(ic))
    lp = live_price(ic["id"]) or {}
    return {
        "id": ic["id"], "name": ic.get("name", ic["id"]),
        "currency": ic["currency"], "price_currency": ic.get("price_currency", ic["currency"]),
        "date": adv["date"], "action": adv["action"], "stance": adv["stance"],
        "exposure": adv["exposure"], "score": adv["score"],
        "price": adv["facts"]["price"], "safety_stop": adv["safety_stop"],
        "components": adv["components"],
        "vs_200d": adv["facts"].get("vs_200d_avg"), "ret_1m": adv["facts"].get("ret_1m"),
        "status": card["status"], "days": card["days"],
        "checks": card.get("checks", {}),
        "quality_ok": q["ok"], "quality_flags": q["flags"],
        "paper": {
            "capital": ic["capital"],
            "equity": live.get("equity", ic["capital"]),
            "revenue": live.get("revenue", 0.0), "revenue_pct": live.get("revenue_pct", 0.0),
            "max_fall_pct": live.get("max_fall_pct", 0.0),
            "current_fall_pct": live.get("current_fall_pct", 0.0),
            "buyhold_revenue": live.get("buyhold_revenue", 0.0),
        },
        "live": {
            "price": lp.get("price"), "as_of_utc": lp.get("fetched_utc"),
            "move_since_close": lv.get("move_since_close"),
            "intraday_pnl": lv.get("intraday_pnl"), "alert": lv.get("alert"),
        },
    }


def write(cfg: dict, items: list[dict], errors: list[str], root: Path) -> Path:
    out = {
        "market": cfg["market"], "currency": cfg["currency"],
        "generated_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds"),
        "instruments": items, "errors": errors,
    }
    p = root / "reports" / "latest.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(_clean(out), indent=1, default=str), encoding="utf-8")
    return p
