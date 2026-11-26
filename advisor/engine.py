"""Orchestration: refresh data, per-instrument advice, weekly Top-10 portfolio,
paper tracking, and the state.json the dashboard reads."""
from __future__ import annotations

import json
import threading
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

from . import mine, news
from . import advisor, notify, portfolio as P, summary
from .backtest import stats
from .data import fetch_yahoo, fetch_yahoo_fx, load_instrument, live_price
from .strategies import compute_signals
from .universe import default_instruments

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STATE = DATA / "state.json"
UNIVERSE = DATA / "universe.json"
PJOURNAL = DATA / "journals" / "_portfolio.csv"
LOCK = threading.Lock()
TOP_KEYS = ("cash", "cash_label", "history_start", "oos_start", "weights", "target_vol", "max_exposure",
            "long_only", "min_score", "rebalance_band", "cost_bps", "trust", "portfolio")


# ---------------------------------------------------------------- config & universe
def load_cfg() -> dict:
    cfg = ROOT / "config.json"
    if not cfg.exists():                  # first run from a fresh clone
        cfg.write_text((ROOT / "config.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    return json.loads(cfg.read_text(encoding="utf-8"))


def load_universe() -> list[dict]:
    if not UNIVERSE.exists():
        DATA.mkdir(exist_ok=True)
        UNIVERSE.write_text(json.dumps(default_instruments(), indent=1), encoding="utf-8")
    return json.loads(UNIVERSE.read_text(encoding="utf-8"))


def save_universe(u: list[dict]) -> None:
    UNIVERSE.write_text(json.dumps(u, indent=1), encoding="utf-8")


def inst_cfg(cfg: dict, inst: dict) -> dict:
    out = {k: cfg[k] for k in TOP_KEYS if k in cfg}
    out["currency"] = inst.get("currency", cfg["app"]["currency"])
    out["capital"] = cfg["app"]["capital"]
    out.update(inst)
    return out


EGP_CASH = {"source": "schedule", "rates": [  # CBE overnight deposit rate; pre-2020 approximate
    ["2000-01-01", 9.25], ["2016-03-17", 10.75], ["2016-06-16", 11.75], ["2016-11-03", 14.75], ["2017-05-21", 16.75],
    ["2017-07-06", 18.75], ["2018-02-15", 17.75], ["2018-03-29", 16.75], ["2019-02-14", 15.75], ["2019-08-22", 14.25],
    ["2019-09-26", 13.25], ["2019-11-14", 12.25], ["2020-03-16", 9.25], ["2020-09-24", 8.75], ["2020-11-12", 8.25],
    ["2022-03-21", 9.25], ["2022-05-19", 11.25], ["2022-10-27", 13.25], ["2022-12-22", 16.25], ["2023-03-30", 18.25],
    ["2023-08-03", 19.25], ["2024-02-01", 21.25], ["2024-03-06", 27.25], ["2025-04-17", 25.0], ["2025-05-22", 24.0],
    ["2025-08-28", 22.0], ["2025-10-02", 21.0], ["2025-12-25", 20.0], ["2026-02-12", 19.0], ["2026-10-29", 20.0]]}


# ---------------------------------------------------------------- data
def refresh_all(cfg, insts, offline=False, log=print):
    frames, errors = {}, []
    for n, inst in enumerate(insts, 1):
        if inst.get("currency") == "EGP" and "cash" not in inst:
            inst = dict(inst, cash=EGP_CASH)
        try:
            frames[inst["id"]] = load_instrument(inst, inst_cfg(cfg, inst), refresh=not offline)
            if not offline:
                time.sleep(0.4)          # be gentle with Yahoo
        except Exception as e:
            errors.append(f"{inst['id']}: {e}")
        if n % 10 == 0:
            log(f"  data {n}/{len(insts)}")
    return frames, errors


# ---------------------------------------------------------------- portfolio journal
def read_pjournal() -> pd.DataFrame:
    if not PJOURNAL.exists():
        return pd.DataFrame(columns=["date", "weights", "logged_at"])
    j = pd.read_csv(PJOURNAL)
    j["date"] = pd.to_datetime(j["date"])
    return j


def holdings(j: pd.DataFrame) -> dict:
    return json.loads(j["weights"].iloc[-1]) if len(j) else {}


def needs_rebalance(j: pd.DataFrame, t: pd.Timestamp) -> bool:
    if not len(j):
        return True
    last = j["date"].iloc[-1]
    if t <= last:
        return False
    week_end = t.weekday() == 4                        # Friday close
    new_week = t.to_period("W-FRI") != last.to_period("W-FRI")
    return (week_end and new_week) or (t - last).days >= 8   # missed a Friday (holiday / PC off)


def portfolio_paper(p: dict, j: pd.DataFrame, cfg: dict) -> dict:
    if not len(j):
        return {"days": 0}
    idx = p["close"].index
    start = j["date"].iloc[0]
    W = pd.DataFrame(0.0, index=idx[idx >= start], columns=p["close"].columns)
    for _, row in j.iterrows():
        w = json.loads(row["weights"])
        W.loc[W.index >= row["date"], :] = 0.0
        for k, v in w.items():
            if k in W:
                W.loc[W.index >= row["date"], k] = v
    sub = {"ret": p["ret"].loc[W.index], "cash_rate": p["cash_rate"].loc[W.index]}
    bt = P.run_backtest(sub, W, cfg["portfolio"]["cost_bps"])
    cap = cfg["app"]["capital"]
    eq = cap * bt["equity"]
    r = bt["ret"].iloc[1:]
    spy = sub["ret"]["SPY"].fillna(0).iloc[1:]
    s, sb = stats(r), stats(spy)
    t = cfg["trust"]
    days = len(bt)
    checks = {
        f"at least {t['min_days']} live days": days >= t["min_days"],
        f"max drawdown better than {t['max_drawdown']:.0%}": bool(s) and s["MaxDD"] > t["max_drawdown"],
        "risk-adjusted return >= S&P 500": bool(s) and bool(sb) and (s.get("Sharpe") or -9) >= (sb.get("Sharpe") or -9) - t["sharpe_tolerance"],
    }
    ok = all(checks.values())
    status = ("TRUSTED (small size)" if ok and days >= t["trusted_days"] else
              "PROBATION (real money at 10-25% of planned size)" if ok else "PAPER ONLY")
    return {"days": days, "start": str(start.date()), "equity": float(eq.iloc[-1]),
            "revenue": float(eq.iloc[-1] - cap), "revenue_pct": float(eq.iloc[-1] / cap - 1),
            "max_fall_pct": float((eq / eq.cummax() - 1).min()),
            "spy_pct": float((1 + spy).prod() - 1) if len(spy) else 0.0,
            "status": status, "checks": checks,
            "curve": [[str(d.date()), round(float(v), 2)] for d, v in eq.items()]}


def orders(old: dict, new: dict, equity: float, prices: dict) -> list[dict]:
    out = []
    for k in sorted(set(old) | set(new), key=lambda x: -(new.get(x, 0))):
        o, n = old.get(k, 0.0), new.get(k, 0.0)
        d = n - o
        if abs(d) < 0.005:
            continue
        px = prices.get(k)
        out.append({"id": k, "action": "BUY" if o == 0 else "SELL ALL" if n == 0 else "ADD" if d > 0 else "TRIM",
                    "from": o, "to": n, "amount": d * equity,
                    "shares": (d * equity / px) if px else None, "price": px})
    return out


# ---------------------------------------------------------------- daily run
def run_daily(offline: bool = False, log=print) -> dict:
    with LOCK:
        t0 = time.time()
        cfg, insts = load_cfg(), load_universe()
        log(f"daily run: {len(insts)} instruments")
        frames, errors = refresh_all(cfg, insts, offline, log)
        meta = {i["id"]: i for i in insts}
        items = {}
        for inst in insts:
            if inst["id"] not in frames:
                continue
            ic = inst_cfg(cfg, inst)
            df = frames[inst["id"]]
            try:
                sig = compute_signals(df, ic)
                advisor.record(advisor.advise(df, sig, ic), advisor.journal_path(ic["id"]))
                it = summary.instrument_summary(ic, df, sig)
                it.update(category=inst.get("category"), kind=inst.get("kind"), follow=inst.get("follow"))
                items[inst["id"]] = it
            except Exception as e:
                errors.append(f"{inst['id']}: {e}")
                traceback.print_exc()

        rank_meta = {k: v for k, v in meta.items() if v.get("kind") == "rank" and k in frames}
        if "SPY" not in frames:
            raise RuntimeError("SPY data is required as the market calendar")
        p = P.build_panel({k: frames[k] for k in rank_meta}, rank_meta, cfg)
        t = p["close"].index[-1]
        j = read_pjournal()
        cur = holdings(j)
        rank = P.rank_at(p, t, rank_meta, cfg, holding=[k for k, v in cur.items() if v > 0])
        rebalanced = False
        prev = dict(cur)
        if needs_rebalance(j, t):
            picked = rank.loc[rank["selected"], "id"].tolist()
            w = P.weights_for(p, t, picked, cfg)
            new = {k: round(float(v), 4) for k, v in w.items() if v > 0}
            row = pd.DataFrame([{"date": str(t.date()), "weights": json.dumps(new),
                                 "logged_at": pd.Timestamp.now("UTC").isoformat(timespec="seconds")}])
            PJOURNAL.parent.mkdir(parents=True, exist_ok=True)
            row.to_csv(PJOURNAL, mode="a", header=not PJOURNAL.exists(), index=False)
            j = read_pjournal()
            if len(j) >= 2:
                prev = json.loads(j["weights"].iloc[-2])
            else:
                prev = {}
            cur, rebalanced = new, True
            log(f"rebalanced: {len(new)} holdings, {sum(new.values()):.0%} invested")
        elif len(j) >= 2:
            prev = json.loads(j["weights"].iloc[-2])
        paper = portfolio_paper(p, j, cfg)
        prices = {k: float(frames[k]["close"].iloc[-1]) for k in frames}
        last_reb = str(j["date"].iloc[-1].date()) if len(j) else None
        state = {
            "generated_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds"),
            "last_bar": str(t.date()), "duration_s": round(time.time() - t0, 1),
            "capital": cfg["app"]["capital"], "currency": cfg["app"]["currency"],
            "portfolio": {
                "holdings": [{"id": k, "weight": v, "name": meta[k]["name"], "category": meta[k].get("category"),
                              "price": prices.get(k), "amount": v * paper.get("equity", cfg["app"]["capital"]),
                              "advice": items.get(k, {}).get("action"), "stop": items.get(k, {}).get("safety_stop")}
                             for k, v in sorted(cur.items(), key=lambda kv: -kv[1])],
                "invested": float(sum(cur.values())), "last_rebalance": last_reb, "rebalanced_today": rebalanced,
                "orders": orders(prev, cur, paper.get("equity", cfg["app"]["capital"]), prices) if last_reb else [],
                "paper": paper,
            },
            "ranking": [dict(r, name=meta[r["id"]]["name"])
                        for r in json.loads(rank.to_json(orient="records"))],
            "instruments": list(items.values()),
            "errors": errors,
        }
        state["actions"] = build_actions(state)
        STATE.write_text(json.dumps(summary._clean(state), default=str), encoding="utf-8")
        log(f"done in {state['duration_s']}s, {len(errors)} error(s)")
        try:
            notify.digest(state, cfg, rebalanced)
        except Exception as e:
            log(f"telegram failed: {e}")
        return state



# ---------------------------------------------------------------- plain BUY / SELL / HOLD instructions
def build_actions(state: dict) -> dict:
    """Personal instructions: the advisor's plan compared with the trades you recorded."""
    return mine.build_actions(state, load_cfg().get("plan"))


# ---------------------------------------------------------------- intraday check
def _live_price(inst: dict) -> float:
    start = (pd.Timestamp.now() - pd.Timedelta(days=10)).strftime("%Y-%m-%d")
    if inst.get("source") == "yahoo_fx":
        df = fetch_yahoo_fx(inst["symbol"], inst["fx"], start)
    else:
        df = fetch_yahoo(inst.get("symbol", inst["id"]), start)
    return float(df["close"].iloc[-1])


def run_check(log=print) -> dict:
    """Hourly look at live prices for the advisor's holdings AND what you own.

    It never re-ranks - the Top-10 is only rebuilt from daily closes. Telegram gets an
    alert only when something YOU own newly breaks its safety stop."""
    with LOCK:
        if not STATE.exists():
            return {}
        state = json.loads(STATE.read_text(encoding="utf-8"))
        uni = {i["id"]: i for i in load_universe()}
        owned = {k: v for k, v in mine.positions(mine.read_trades()).items() if v["units"] > mine.EPS}
        model = {h["id"]: h for h in state["portfolio"]["holdings"]}
        inst = {i["id"]: i for i in state.get("instruments", [])}
        prices, alerts, alert_ids, move_pnl = {}, [], [], 0.0
        equity = state["portfolio"]["paper"].get("equity", state["capital"])
        for i in sorted(set(model) | set(owned)):
            try:
                live = _live_price(uni.get(i, {"id": i}))
                prices[i] = live
                if i in model:
                    h = model[i]
                    h["live_price"], h["live_move"] = live, (live / h["price"] - 1 if h["price"] else 0.0)
                    move_pnl += h["weight"] * equity * h["live_move"]
                stop = model.get(i, {}).get("stop") or inst.get(i, {}).get("safety_stop")
                if i in owned and stop and live <= stop:
                    alerts.append(f"SELL ALL {i} now - you hold {owned[i]['units']:g} units; "
                                  f"at {live:,.2f} it fell below its safety stop {stop:,.2f}")
                    alert_ids.append(i)
                time.sleep(0.3)
            except Exception as e:
                log(f"check {i}: {e}")
        before = set((state.get("live") or {}).get("alert_ids", []))
        new = [a for a, i in zip(alerts, alert_ids) if i not in before]
        state["live"] = {"checked_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds"),
                         "pnl_today": move_pnl, "alerts": alerts, "alert_ids": alert_ids, "prices": prices}
        state["actions"] = build_actions(state)
        STATE.write_text(json.dumps(state, default=str), encoding="utf-8")
        log(f"check: {len(prices)} prices, you own {len(owned)}, {len(alerts)} alert(s), {len(new)} new")
        if new:
            try:
                notify.alerts(new, load_cfg())
            except Exception as e:
                log(f"telegram failed: {e}")
        return state


# ---------------------------------------------------------------- news
NEWS_ALERTED = DATA / "news" / "alerted.json"


def run_news(log=print) -> dict:
    """Collect headlines for the advisor's picks and candidates, what you own, and the market.
    Telegram warns once a day per instrument when something you OWN gets a burst of bad news."""
    if not STATE.exists():
        return {}
    state = json.loads(STATE.read_text(encoding="utf-8"))
    names = {i["id"]: i.get("name", i["id"]) for i in state.get("instruments", [])}
    owned = [k for k, v in mine.positions(mine.read_trades()).items() if v["units"] > mine.EPS]
    model = [h["id"] for h in state["portfolio"]["holdings"]]
    top = [r["id"] for r in sorted(state.get("ranking", []), key=lambda r: r.get("rank", 99))[:14]]
    watch = [i["id"] for i in state.get("instruments", []) if i.get("kind") == "watch"]
    ids = list(dict.fromkeys(model + owned + top + watch))
    res = news.collect(ids, names, log=log)
    today = pd.Timestamp.now(tz=load_cfg()["schedule"].get("timezone", "Asia/Dubai")).strftime("%Y-%m-%d")
    news.log_daily(today)
    bad = news.bad_news(res["pulse"], owned)
    done = json.loads(NEWS_ALERTED.read_text()) if NEWS_ALERTED.exists() else {}
    fresh = {i: why for i, why in bad.items() if i not in done.get(today, [])}
    if fresh:
        try:
            notify.send("📰 <b>News warning on what you own</b>\n" + "\n".join(
                f"• <b>{i}</b>: {html_escape(why)}" for i, why in fresh.items()) +
                "\nNews alone doesn't trigger a sale - the safety stop does. Check the chart before acting.", load_cfg())
        except Exception as e:
            log(f"telegram failed: {e}")
        done = {today: done.get(today, []) + list(fresh)}
        NEWS_ALERTED.write_text(json.dumps(done))
    return res


def html_escape(t: str) -> str:
    import html as _h
    return _h.escape(t)


# ---------------------------------------------------------------- backtest for the "How reliable" tab
def run_backtest(offline: bool = True, log=print) -> dict:
    cfg, insts = load_cfg(), load_universe()
    meta = {i["id"]: i for i in insts if i.get("kind") == "rank"}
    frames, _ = refresh_all(cfg, list(meta.values()), offline, log)
    p = P.build_panel(frames, {k: meta[k] for k in frames}, cfg)
    W = P.target_weights(p, {k: meta[k] for k in frames}, cfg, start="2006-01-01")
    bt = P.run_backtest(p, W, cfg["portfolio"]["cost_bps"]).loc["2006-01-01":]
    bm = P.benchmarks(p)
    res = P.summarize(bt, bm, cfg["oos_start"])
    monthly = bt["equity"].resample("ME").last()
    spy = (1 + bm["SPY"].loc[bt.index]).cumprod().resample("ME").last()
    out = {"generated_utc": pd.Timestamp.now("UTC").isoformat(timespec="seconds"),
           "period": [str(bt.index[0].date()), str(bt.index[-1].date())], "oos_start": cfg["oos_start"],
           "table": {k: v for k, v in res.items() if k not in ("yearly",)},
           "yearly": json.loads(res["yearly"].reset_index().to_json(orient="records")),
           "curve": [[str(d.date()), round(float(a), 4), round(float(b), 4)] for d, a, b in zip(monthly.index, monthly, spy)]}
    (DATA / "backtest.json").write_text(json.dumps(summary._clean(out), default=str), encoding="utf-8")
    log("backtest saved")
    return out
