"""Optional Telegram messages. Put TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in
secrets.env (next to config.json) and set "telegram": {"enabled": true} in config.json."""
from __future__ import annotations

import html
import os
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent


def _secrets() -> dict:
    out = dict(os.environ)
    f = ROOT / "secrets.env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"')
    return out


def send(text: str, cfg: dict) -> bool:
    if not cfg.get("telegram", {}).get("enabled"):
        return False
    s = _secrets()
    tok, chat = s.get("TELEGRAM_BOT_TOKEN"), s.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("Telegram enabled but TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing in secrets.env")
        return False
    r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": text[:4000], "parse_mode": "HTML",
                            "disable_web_page_preview": True}, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Telegram error {r.status_code}")   # never echo the URL: it holds the token
    return True


def digest(state: dict, cfg: dict, rebalanced: bool) -> bool:
    pf = state["portfolio"]
    pp = pf["paper"]
    cur = state["currency"]
    L = [f"<b>📊 Advisor - {html.escape(state['last_bar'])} close</b>",
         f"Paper portfolio: {cur} {pp.get('equity', state['capital']):,.0f} "
         f"({pp.get('revenue_pct', 0):+.1%}) · {html.escape(pp.get('status', 'PAPER ONLY'))} · day {pp.get('days', 0)}/60"]
    a = state.get("actions")
    if a:
        icon = {"BUY": "🟢", "BUY MORE": "🟢", "SELL ALL": "🔴", "SELL PART": "🟠", "HOLD": "🔵", "NEXT": "⏳"}
        pc = a.get("plan_currency", cur)
        L += ["", f"<b>👉 {html.escape(a['headline'])}</b>"]
        for x in a["items"]:
            if x["action"] == "NEXT":
                continue
            qty = f" ≈ {x['shares']:,.2f} units @ {x['price']:,.2f}" if x.get("shares") else ""
            L.append(f"{icon[x['action']]} <b>{x['action']} {html.escape(x['id'])}</b> {pc} {x['amount_plan']:,.0f}{qty}")
        nxt = [x["id"] for x in a["items"] if x["action"] == "NEXT"]
        if nxt:
            L.append("⏳ Next with new money: " + ", ".join(html.escape(i) for i in nxt[:5]))
        if a.get("cash_left_usd", 0) >= 1:
            L.append(f"💵 Cash waiting: {pc} {a['cash_left_usd'] * a.get('usd_rate', 1):,.0f}")
        L.append(f"Next review: {html.escape(a['next_review'])}")
    try:
        from . import news
        pl = news.load_pulse().get("by_id", {})
        held = [h["id"] for h in pf["holdings"]]
        moods = [f"{'😀' if pl[i]['mood'] == 'good' else '😟' if pl[i]['mood'] == 'bad' else '😐'} {i}" for i in held if i in pl]
        if moods:
            L += ["", "<b>📰 News mood (48h)</b>: " + " · ".join(moods)]
    except Exception:
        pass
    watch = [i for i in state["instruments"] if i.get("kind") == "watch"]
    if watch:
        L += ["", "<b>Watch list</b>"]
        plain = {"ENTER LONG": "BUY", "ADD": "BUY MORE", "REDUCE": "SELL PART",
                 "EXIT (sell everything)": "SELL ALL", "STAY OUT": "AVOID"}
        L += [f"• {html.escape(i['id'])}: {plain.get(i['action'], i['action'])} ({i['exposure']:.0%} of its own budget)" for i in watch]
    if state.get("errors"):
        L += ["", f"⚠️ {len(state['errors'])} data error(s) - see the app"]
    L += ["", "<i>Paper trading only - not financial advice.</i>"]
    return send("\n".join(L), cfg)


def alerts(items: list[str], cfg: dict) -> bool:
    return send("<b>🚨 Advisor alert</b>\n" + "\n".join(f"• {html.escape(a)}" for a in items), cfg)
