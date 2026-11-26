"""What YOU actually own: a ledger of the trades you record, your positions, and
personal BUY / SELL / HOLD instructions built from the advisor's plan.

The model's paper portfolio (the track record) is separate and is never changed by
what you record here.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
TRADES = DATA / "my_trades.json"
_LOCK = threading.Lock()
EPS = 1e-9

# A position is only re-sized when it is clearly off target, so prices moving a little
# don't create a stream of tiny trades.
BAND_REL, BAND_MIN = 0.25, 100.0

PLAIN = {"ENTER LONG": "BUY", "ADD": "BUY MORE", "HOLD": "HOLD", "REDUCE": "SELL PART",
         "EXIT (sell everything)": "SELL ALL", "STAY OUT": "SELL ALL"}


# ---------------------------------------------------------------- ledger
def read_trades() -> list[dict]:
    if not TRADES.exists():
        return []
    return json.loads(TRADES.read_text(encoding="utf-8"))


def _write(trades: list[dict]) -> None:
    DATA.mkdir(exist_ok=True)
    tmp = TRADES.with_suffix(".tmp")
    tmp.write_text(json.dumps(trades, indent=1), encoding="utf-8")
    os.replace(tmp, TRADES)


def add_trade(inst_id: str, side: str, units: float, price: float, day: str | None = None,
              fee: float = 0.0, known_ids: set[str] | None = None) -> dict:
    side = side.upper()
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    if known_ids is not None and inst_id not in known_ids:
        raise ValueError(f"{inst_id} is not in the advisor's list - add it in Settings first")
    units, price, fee = float(units), float(price), float(fee or 0)
    if units <= 0 or price <= 0 or fee < 0:
        raise ValueError("units and price must be above zero")
    day = day or date.today().isoformat()
    date.fromisoformat(day)
    with _LOCK:
        trades = read_trades()
        if side == "SELL":
            held = positions(trades).get(inst_id, {}).get("units", 0.0)
            if units > held + 1e-6:
                raise ValueError(f"you only hold {held:g} units of {inst_id}")
        t = {"tid": uuid.uuid4().hex[:10], "id": inst_id, "side": side, "units": units, "price": price,
             "fee": fee, "date": day, "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        trades.append(t)
        _write(trades)
        return t


CASH = "CASH"


def add_cash(amount: float, currency: str, usd_rate: float, day: str | None = None,
             side: str = "DEPOSIT") -> dict:
    """Money you put in (DEPOSIT) or took out (WITHDRAW). Stored in its own currency;
    usd_rate is units of that currency per 1 USD (AED is pegged at 3.6725)."""
    side = side.upper()
    if side not in ("DEPOSIT", "WITHDRAW"):
        raise ValueError("side must be DEPOSIT or WITHDRAW")
    amount = float(amount)
    if amount <= 0:
        raise ValueError("amount must be above zero")
    day = day or date.today().isoformat()
    date.fromisoformat(day)
    with _LOCK:
        trades = read_trades()
        if side == "WITHDRAW" and amount / usd_rate > cash_usd(trades) + 1e-6:
            raise ValueError("that is more than the cash you have left")
        t = {"tid": uuid.uuid4().hex[:10], "id": CASH, "side": side, "units": amount, "price": 1 / usd_rate,
             "currency": currency, "fee": 0.0, "date": day,
             "logged_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        trades.append(t)
        _write(trades)
        return t


def cash_usd(trades: list[dict]) -> float:
    """Cash not yet invested: deposits - withdrawals - money spent on buys + money from sells."""
    c = 0.0
    for t in trades:
        v = t["units"] * t["price"]
        if t["id"] == CASH:
            c += v if t["side"] == "DEPOSIT" else -v
        elif t["side"] == "BUY":
            c -= v + t["fee"]
        else:
            c += v - t["fee"]
    return c


def deposits(trades: list[dict]) -> dict:
    tot: dict[str, float] = {}
    for t in trades:
        if t["id"] == CASH:
            tot[t.get("currency", "USD")] = tot.get(t.get("currency", "USD"), 0.0) + (t["units"] if t["side"] == "DEPOSIT" else -t["units"])
    return tot


def delete_trade(tid: str) -> bool:
    with _LOCK:
        trades = read_trades()
        keep = [t for t in trades if t["tid"] != tid]
        if len(keep) == len(trades):
            return False
        positions(keep)                     # refuses if removing a buy would leave a sell uncovered
        _write(keep)
        return True


def positions(trades: list[dict]) -> dict:
    """Average-cost bookkeeping: units, cost of what is still held, realised profit."""
    book: dict[str, dict] = {}
    for t in sorted(trades, key=lambda t: (t["date"], t["logged_utc"])):
        if t["id"] == CASH:
            continue
        p = book.setdefault(t["id"], {"units": 0.0, "cost": 0.0, "realised": 0.0, "first": t["date"], "fees": 0.0})
        p["fees"] += t["fee"]
        if t["side"] == "BUY":
            if p["units"] <= EPS:
                p["first"] = t["date"]
            p["units"] += t["units"]
            p["cost"] += t["units"] * t["price"] + t["fee"]
        else:
            if t["units"] > p["units"] + 1e-6:
                raise ValueError(f"the trades of {t['id']} would sell more units than were bought")
            avg = p["cost"] / p["units"] if p["units"] > EPS else 0.0
            p["realised"] += t["units"] * (t["price"] - avg) - t["fee"]
            p["cost"] -= avg * t["units"]
            p["units"] -= t["units"]
            if p["units"] <= 1e-6:
                p["units"], p["cost"] = 0.0, 0.0
    return book


# ---------------------------------------------------------------- prices and plan
def _lookups(state: dict):
    inst = {i["id"]: i for i in state.get("instruments", [])}
    model = {h["id"]: h for h in state["portfolio"]["holdings"]}
    live = (state.get("live") or {}).get("prices", {})

    def price(i):
        if i in live:
            return live[i]
        h = model.get(i, {})
        return h.get("live_price") or inst.get(i, {}).get("price") or h.get("price")

    def stop(i):
        return model.get(i, {}).get("stop") or inst.get(i, {}).get("safety_stop")

    return inst, model, price, stop


def summary(state: dict) -> dict:
    trades = read_trades()
    book = positions(trades)
    inst, model, price, stop = _lookups(state)
    rows, totals = [], {}
    for i, p in book.items():
        cur = inst.get(i, {}).get("price_currency") or inst.get(i, {}).get("currency") or state.get("currency", "USD")
        tot = totals.setdefault(cur, {"cost": 0.0, "value": 0.0, "unrealised": 0.0, "realised": 0.0})
        tot["realised"] += p["realised"]
        if p["units"] <= EPS:
            continue
        px = price(i)
        value = p["units"] * px if px else None
        pnl = value - p["cost"] if value is not None else None
        tot["cost"] += p["cost"]
        tot["value"] += value or 0.0
        tot["unrealised"] += pnl or 0.0
        rows.append({"id": i, "name": inst.get(i, {}).get("name", i), "currency": cur, "units": p["units"],
                     "avg_cost": p["cost"] / p["units"], "cost": p["cost"], "price": px, "value": value,
                     "pnl": pnl, "pnl_pct": pnl / p["cost"] if pnl is not None and p["cost"] else None,
                     "since": p["first"], "stop": stop(i), "in_plan": i in model})
    rows.sort(key=lambda r: -(r["value"] or 0))
    return {"positions": rows, "totals": totals, "cash_usd": cash_usd(trades), "deposits": deposits(trades),
            "trades": sorted(trades, key=lambda t: (t["date"], t["logged_utc"]), reverse=True)}


def _next_review(last_bar: str) -> str:
    import pandas as pd
    d = pd.Timestamp(last_bar)
    fri = d + pd.Timedelta(days=(4 - d.weekday()) % 7 or 7)
    return f"after the close on Friday {fri.strftime('%d %b')} (new list on Saturday morning)"


def build_actions(state: dict, plan: dict | None = None) -> dict:
    """Clear instructions for YOUR money.

    Money comes in monthly. New cash goes to the plan holdings that are furthest below
    their target, best-ranked first, in buys of at least `min_trade_usd` (so fees don't eat
    small buys). With little money the plan holds fewer, stronger positions; it widens to
    the full Top-10 as the pot grows. Positions are sold only when they leave the plan or
    break their safety stop - never just to rebalance."""
    plan = plan or {}
    rate = float(plan.get("usd_rate", 1.0))                 # plan currency per USD
    pcur = plan.get("currency", "USD")
    min_trade = float(plan.get("min_trade_usd", 50))
    inst, model, price, stop = _lookups(state)
    trades = read_trades()
    book = {i: p for i, p in positions(trades).items() if p["units"] > EPS}
    cash = cash_usd(trades)
    rank = {r["id"]: r for r in state.get("ranking", [])}
    items = []

    def add(i, action, amount, units, why, urgent=False):
        px = price(i)
        items.append({"id": i, "name": inst.get(i, {}).get("name") or model.get(i, {}).get("name", i),
                      "action": action, "amount": amount, "amount_plan": amount * rate if amount is not None else None,
                      "shares": units, "price": px, "owned": book.get(i, {}).get("units", 0.0),
                      "weight": model.get(i, {}).get("weight", 0.0), "stop": stop(i), "why": why,
                      "urgent": urgent, "currency": "USD"})

    value = {i: p["units"] * (price(i) or 0) for i, p in book.items()}
    freed = 0.0
    # 1) sells: broken stops and holdings that left the plan
    for i, p in book.items():
        px, st = price(i), stop(i)
        if px and st and px <= st:
            add(i, "SELL ALL", value[i], p["units"], f"Fell below its safety stop {st:,.2f} - the uptrend has broken", urgent=True)
            freed += value[i]
        elif i not in model:
            if inst.get(i, {}).get("kind") == "watch" and PLAIN.get(inst[i].get("action"), "HOLD") not in ("SELL ALL",):
                add(i, "HOLD", value[i], None, "Watch-only instrument; its own trend signal still says hold")
                continue
            r = rank.get(i)
            add(i, "SELL ALL", value[i], p["units"], "Dropped out of the advisor's Top 10"
                + (f" (now ranked #{r['rank']}" + (f": {r['why_not']})" if r.get("why_not") else ")") if r else ""))
            freed += value[i]
    sold = {x["id"] for x in items if x["action"] == "SELL ALL"}

    # 2) how many positions the pot can carry, and their targets
    kept = sum(v for i, v in value.items() if i not in sold)
    pot = kept + cash + freed
    invested = float(state["portfolio"].get("invested", 1.0)) or 1.0
    order_ = sorted((i for i in model if not (price(i) and stop(i) and price(i) <= stop(i))),
                    key=lambda i: rank.get(i, {}).get("rank", 99))
    held_now = [i for i in order_ if i in book and i not in sold]
    k = max(len(held_now), min(len(order_), int(pot * invested // min_trade)))
    while True:          # shrink until every new position is worth at least one minimum buy
        chosen = held_now + [i for i in order_ if i not in held_now][: max(0, k - len(held_now))]
        wsum = sum(model[i]["weight"] for i in chosen) or 1.0
        target = {i: model[i]["weight"] / wsum * invested * pot for i in chosen}
        if k <= len(held_now) or all(target[i] >= min_trade for i in chosen if i not in held_now):
            break
        k -= 1

    # 3) spend available cash on the biggest gaps, best rank first
    avail = cash + freed
    gaps = sorted(chosen, key=lambda i: (-(target[i] - value.get(i, 0.0)), rank.get(i, {}).get("rank", 99)))
    planned = set()
    for i in gaps:
        gap = target[i] - value.get(i, 0.0)
        amt = min(gap, avail)
        px = price(i)
        if amt >= min_trade and px:
            new = i not in book
            add(i, "BUY" if new else "BUY MORE", amt, amt / px,
                (f"Ranked #{rank.get(i, {}).get('rank', '?')} of {len(rank)} - strong and steady uptrend" if new
                 else f"Top it up towards its target of {target[i] * rate:,.0f} {pcur}"))
            avail -= amt
            planned.add(i)
    # 3b) what the next deposits will go to
    for i in order_:
        if i in planned or i in book:
            continue
        add(i, "NEXT", None, None, f"Ranked #{rank.get(i, {}).get('rank', '?')} - joins with a coming deposit")
    # 4) holds
    for i, p in book.items():
        if i in sold or i in planned or i not in model:
            continue
        st = stop(i)
        add(i, "HOLD", value[i], None, "Keep it" + (f". Sell if it falls below {st:,.2f}" if st else ""))

    order = {"SELL ALL": 0, "SELL PART": 1, "BUY": 2, "BUY MORE": 3, "HOLD": 4, "NEXT": 5}
    items.sort(key=lambda x: (not x["urgent"], order[x["action"]], rank.get(x["id"], {}).get("rank", 99)))
    n_buy = sum(x["action"] in ("BUY", "BUY MORE") for x in items)
    n_sell = sum(x["action"] in ("SELL ALL", "SELL PART") for x in items)
    urgent = [x["id"] for x in items if x["urgent"]]
    if urgent:
        head = "SELL NOW: " + ", ".join(urgent)
    elif n_buy or n_sell:
        head = "To do: " + " · ".join(p for p in (f"{n_sell} to sell" if n_sell else "", f"{n_buy} to buy" if n_buy else "") if p)
    elif not trades:
        head = f"Start: add your first {plan.get('monthly', 500):,.0f} {pcur}"
    elif cash >= 1:
        head = f"Nothing to buy yet - {cash * rate:,.0f} {pcur} waiting for the next deposit"
    else:
        head = "Nothing to do - HOLD everything"
    return {"headline": head, "items": items, "personal": bool(trades), "currency": "USD",
            "plan_currency": pcur, "usd_rate": rate, "monthly": plan.get("monthly"),
            "cash_usd": cash, "cash_left_usd": max(0.0, avail), "pot_usd": pot, "positions_target": len(chosen),
            "min_trade_usd": min_trade, "next_review": _next_review(state["last_bar"]),
            "note": "Buys of less than " + f"{min_trade * rate:,.0f} {pcur}" + " wait for more money, so broker fees stay small."
                    " Paper-trading stage: the rules are still being proven."}


def build_model_actions(state: dict) -> dict:
    """The advisor's own advice for its model portfolio - independent of what you own."""
    pf = state["portfolio"]
    inst = {i["id"]: i for i in state.get("instruments", [])}
    rank = {r["id"]: r for r in state.get("ranking", [])}
    held = {h["id"]: h for h in pf["holdings"]}
    live = (state.get("live") or {}).get("prices", {})
    orders = {o["id"]: o for o in pf.get("orders", [])} if pf.get("rebalanced_today") else {}
    equity = pf.get("paper", {}).get("equity", state.get("capital", 10000))
    items = []

    def add(i, action, amount, shares, price, weight, why, urgent=False):
        items.append({"id": i, "name": held.get(i, {}).get("name") or inst.get(i, {}).get("name", i),
                      "action": action, "amount": amount, "shares": shares, "price": price,
                      "weight": weight, "why": why, "urgent": urgent, "currency": "USD"})

    for i, o in orders.items():
        if o["to"] <= 0:
            act, why = "SELL ALL", "Dropped out of the top 20 or its trend turned down"
        elif o["from"] <= 0:
            r = rank.get(i, {})
            act, why = "BUY", f"Ranked #{r.get('rank', '?')} of {len(rank)} - strong and steady uptrend over 3-12 months"
        elif o["to"] > o["from"]:
            act, why = "BUY MORE", "Still strong; its share of the portfolio goes up"
        else:
            act, why = "SELL PART", "Still held, but its share goes down"
        add(i, act, abs(o["amount"]), abs(o.get("shares") or 0), o.get("price"), o["to"], why)
    for i, h in held.items():
        px = live.get(i) or h.get("live_price") or h["price"]
        if h.get("stop") and px and px <= h["stop"]:
            items = [x for x in items if x["id"] != i]
            add(i, "SELL ALL", h["amount"], None, px, h["weight"],
                f"Fell below its safety stop {h['stop']:,.2f} - the uptrend has broken", urgent=True)
        elif i not in orders:
            add(i, "HOLD", h["amount"], None, px, h["weight"],
                f"In the advisor's list since the {pf.get('last_rebalance')} close. Keep it - or buy it if you don't own it yet"
                + (f". Sell if it falls below {h['stop']:,.2f}" if h.get("stop") else ""))
    order = {"SELL ALL": 0, "SELL PART": 1, "BUY": 2, "BUY MORE": 3, "HOLD": 4}
    items.sort(key=lambda x: (not x["urgent"], order[x["action"]], -(x["weight"] or 0)))
    n_buy = sum(x["action"] in ("BUY", "BUY MORE") for x in items)
    n_sell = sum(x["action"] in ("SELL ALL", "SELL PART") for x in items)
    urgent = [x["id"] for x in items if x["urgent"]]
    if urgent:
        head = "SELL NOW: " + ", ".join(urgent)
    elif orders and (n_buy or n_sell):
        head = "This week: " + " · ".join(p for p in (f"{n_buy} to buy" if n_buy else "", f"{n_sell} to sell" if n_sell else "") if p)
    else:
        head = f"No changes since {pf.get('last_rebalance')} - the advisor keeps all {len(held)}" if held else "All in cash - nothing passes the filters"
    # the list as it would be rebuilt from the latest close (refreshed by every daily run)
    today = [r["id"] for r in sorted(state.get("ranking", []), key=lambda r: r.get("rank", 99)) if r.get("selected")]
    fresh = {"as_of": state.get("last_bar"),
             "add": [{"id": i, "name": rank[i].get("name", i), "rank": rank[i].get("rank")} for i in today if i not in held],
             "drop": [{"id": i, "name": held[i].get("name", i), "rank": rank.get(i, {}).get("rank"),
                       "why": rank.get(i, {}).get("why_not") or "weaker than the others now"} for i in held if i not in today],
             "count": len(today)}
    cash_w = max(0.0, 1 - pf.get("invested", 0))
    return {"headline": head, "items": items, "equity": equity, "currency": "USD", "fresh": fresh,
            "cash_weight": cash_w, "cash_amount": cash_w * equity, "rebalanced": bool(orders),
            "last_rebalance": pf.get("last_rebalance"), "next_review": _next_review(state["last_bar"])}
