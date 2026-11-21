"""Advisor hub: collects the latest advice from every advisor repo, writes
docs/data.json for the phone dashboard, and sends one Telegram message.

Environment (GitHub Actions secrets):
  GH_READ_TOKEN        fine-grained token, read-only "Contents" on the advisor repos
  TELEGRAM_BOT_TOKEN   from @BotFather            (optional - no Telegram without it)
  TELEGRAM_CHAT_ID     your chat id with the bot  (optional - see README)
  HUB_MODE             "digest" (always send) or "watch" (send only on changes/alerts)

This repo is PUBLIC: never print tokens or the chat id.
"""
from __future__ import annotations

import csv
import html
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
DUBAI = timezone(timedelta(hours=4))
API = "https://api.github.com"


# ---------------------------------------------------------------- GitHub reads
def gh_raw(owner: str, repo: str, path: str, token: str) -> str | None:
    r = requests.get(f"{API}/repos/{owner}/{repo}/contents/{path}",
                     headers={"Authorization": f"Bearer {token}",
                              "Accept": "application/vnd.github.raw+json",
                              "X-GitHub-Api-Version": "2022-11-28"}, timeout=30)
    if r.status_code == 404:
        return None
    if r.status_code in (401, 403):
        raise PermissionError(f"token cannot read {repo} (HTTP {r.status_code}) - check GH_READ_TOKEN repository access")
    r.raise_for_status()
    return r.text


def read_history(text: str | None, rows: int) -> list[dict]:
    if not text:
        return []
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            out.append({"date": row["date"], "close": float(row["close"]),
                        "score": float(row["score"]), "position": float(row["position"]),
                        "action": row.get("action", "")})
        except (KeyError, ValueError):
            continue
    return out[-rows:]


def collect(cfg: dict, token: str) -> dict:
    now = datetime.now(timezone.utc)
    markets = []
    for src in cfg["sources"]:
        m = {"key": src["key"], "label": src["label"], "flag": src["flag"], "repo": src["repo"],
             "instruments": [], "errors": [], "generated_utc": None, "stale": True}
        try:
            raw = gh_raw(cfg["owner"], src["repo"], "reports/latest.json", token)
            if raw is None:
                m["errors"].append("no reports/latest.json yet - the advisor has not run with the summary step")
            else:
                latest = json.loads(raw)
                m["generated_utc"] = latest.get("generated_utc")
                m["errors"] += latest.get("errors", [])
                age = now - datetime.fromisoformat(latest["generated_utc"])
                m["stale"] = age > timedelta(hours=cfg["stale_after_hours"])
                m["age_hours"] = round(age.total_seconds() / 3600, 1)
                for inst in latest.get("instruments", []):
                    jpath = src.get("journal", {}).get(inst["id"], f"data/journal_{inst['id']}.csv")
                    inst["history"] = read_history(gh_raw(cfg["owner"], src["repo"], jpath, token),
                                                   cfg["history_rows"])
                    m["instruments"].append(inst)
        except Exception as e:  # one broken source must not hide the others
            m["errors"].append(f"{type(e).__name__}: {e}")
        markets.append(m)
    return {"generated_utc": now.isoformat(timespec="seconds"), "markets": markets}


# ---------------------------------------------------------------- change detection
def changes(prev: dict | None, cur: dict) -> list[str]:
    if not prev:
        return []
    old = {(m["key"], i["id"]): i for m in prev.get("markets", []) for i in m.get("instruments", [])}
    out = []
    for m in cur["markets"]:
        for i in m["instruments"]:
            o = old.get((m["key"], i["id"]))
            if not o:
                continue
            if o.get("date") != i.get("date") and o.get("action") != i.get("action"):
                out.append(f"{m['flag']} {i['id']}: {o.get('action')} → <b>{i.get('action')}</b>")
            if o.get("status", "")[:9] != i.get("status", "")[:9]:
                out.append(f"{m['flag']} {i['id']}: trust status now <b>{html.escape(i.get('status', ''))}</b>")
    return out


def alerts(cur: dict) -> list[str]:
    out = []
    for m in cur["markets"]:
        for e in m["errors"]:
            out.append(f"{m['flag']} {m['label']}: {html.escape(str(e))[:160]}")
        if m["stale"] and m["generated_utc"]:
            out.append(f"{m['flag']} {m['label']}: no fresh run for {m.get('age_hours')}h - check its Actions tab")
        for i in m["instruments"]:
            a = (i.get("live") or {}).get("alert")
            if a:
                out.append(f"{m['flag']} {i['id']}: {html.escape(a)}")
    return out


# ---------------------------------------------------------------- Telegram
ICON = {"ENTER": "🟢", "ADD": "🟢", "HOLD": "🔵", "REDUCE": "🟠", "EXIT": "🔴", "STAY": "⚪"}


def icon(action: str) -> str:
    return ICON.get((action or "").split(" ")[0], "⚪")


def money(x: float, cur: str) -> str:
    return f"{'+' if x >= 0 else '-'}{cur} {abs(x):,.0f}"


def message(cfg: dict, cur: dict, chg: list[str], alr: list[str]) -> str:
    t = datetime.now(DUBAI).strftime("%a %d %b, %H:%M Dubai")
    L = [f"<b>📊 Advisor digest</b> — {t}"]
    for m in cur["markets"]:
        L.append("")
        L.append(f"<b>{m['flag']} {m['label']}</b>")
        if not m["instruments"]:
            L.append("  (no data)")
        for i in m["instruments"]:
            p = i.get("paper", {})
            warn = " ⚠️data" if not i.get("quality_ok", True) else ""
            L.append(f"{icon(i['action'])} <b>{html.escape(i['id'])}</b> {html.escape(i['action'])} "
                     f"{i['exposure']:.0%}{warn}")
            L.append(f"    score {i['score']:+.2f} · paper {money(p.get('revenue', 0), i['currency'])} "
                     f"· day {i.get('days', 0)}/60")
    if chg:
        L += ["", "<b>🔁 Changes</b>"] + [f"• {c}" for c in chg]
    if alr:
        L += ["", "<b>⚠️ Alerts</b>"] + [f"• {a}" for a in alr]
    L += ["", f"<a href=\"{cfg['dashboard_url']}\">Open dashboard</a> · paper trading only, not advice"]
    return "\n".join(L)


def send_telegram(text: str) -> None:
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("Telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) - skipping message.")
        return
    r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", json={
        "chat_id": chat, "text": text[:4000], "parse_mode": "HTML",
        "disable_web_page_preview": True}, timeout=30)
    if not r.ok:  # print Telegram's description only - never the URL (it contains the token)
        desc = r.json().get("description", r.status_code) if r.headers.get("content-type", "").startswith("application/json") else r.status_code
        raise RuntimeError(f"Telegram send failed: {desc}")
    print("Telegram message sent.")


# ---------------------------------------------------------------- main
def main() -> int:
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    token = os.environ.get("GH_READ_TOKEN")
    if not token:
        print("ERROR: GH_READ_TOKEN secret is not set (see README).", file=sys.stderr)
        return 1
    mode = os.environ.get("HUB_MODE", "digest")
    DOCS.mkdir(exist_ok=True)
    data_file = DOCS / "data.json"
    prev = json.loads(data_file.read_text(encoding="utf-8")) if data_file.exists() else None

    cur = collect(cfg, token)
    chg, alr = changes(prev, cur), alerts(cur)
    cur["changes"], cur["alerts"] = chg, alr
    data_file.write_text(json.dumps(cur, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n = sum(len(m["instruments"]) for m in cur["markets"])
    print(f"collected {n} instruments from {len(cur['markets'])} advisors; {len(chg)} change(s), {len(alr)} alert(s)")

    if mode == "digest" or chg or alr:
        send_telegram(message(cfg, cur, chg, alr))
    else:
        print("watch run: nothing changed, no message sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
