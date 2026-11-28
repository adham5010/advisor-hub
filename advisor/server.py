"""Local web app: dashboard + JSON API + built-in scheduler.

    python -m advisor serve        (start.bat does this)

Open http://localhost:8000 on the PC, or http://<pc-name>:8000 from your phone
over Tailscale. Set "pin" in config.json to require a PIN.
"""
from __future__ import annotations

import collections
import hmac
import json
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import engine, mine
from .data import fetch_yahoo

WEB = Path(__file__).resolve().parent / "web"
LOG = collections.deque(maxlen=200)
JOB = {"running": None, "started": None, "last": {}}


def log(msg: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  {msg}"
    LOG.append(line)
    print(line, flush=True)


NEWS_LOCK = threading.Lock()


def run_news_job() -> None:
    """News runs on its own lock so it never blocks the daily run or the price checks."""
    if not NEWS_LOCK.acquire(blocking=False):
        return
    def work():
        try:
            engine.run_news(log=log)
        except Exception as e:
            log(f"news FAILED: {e}")
        finally:
            NEWS_LOCK.release()
    threading.Thread(target=work, daemon=True).start()


def _run_stocks():
    from . import notify, stocks
    cfg = engine.load_cfg()
    return stocks.run(log=log, notify_fn=lambda m: notify.send(m, cfg))


def run_job(kind: str) -> bool:
    """Run a job in a background thread. Returns False if one is already running."""
    if JOB["running"]:
        return False

    def work():
        JOB.update(running=kind, started=time.time())
        try:
            log(f"job {kind} started")
            {"daily": lambda: engine.run_daily(log=log), "check": lambda: engine.run_check(log=log),
             "backtest": lambda: engine.run_backtest(offline=True, log=log),
             "stocks": lambda: _run_stocks()}[kind]()
            JOB["last"][kind] = {"ok": True, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        except Exception as e:
            log(f"job {kind} FAILED: {e}")
            traceback.print_exc()
            JOB["last"][kind] = {"ok": False, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "error": str(e)}
        finally:
            JOB.update(running=None, started=None)
            log(f"job {kind} finished")
    threading.Thread(target=work, daemon=True).start()
    return True


# ---------------------------------------------------------------- app
app = FastAPI(title="Advisor", docs_url=None, redoc_url=None)


def pin_required() -> str:
    return str(engine.load_cfg()["app"].get("pin") or "")


def _token(pin: str) -> str:
    """The cookie holds a keyed hash of the PIN, never the PIN itself."""
    return hmac.new(_secret(), pin.encode(), "sha256").hexdigest()


def _secret() -> bytes:
    f = engine.DATA / ".cookie_secret"
    if not f.exists():
        import secrets as _s
        engine.DATA.mkdir(exist_ok=True)
        f.write_text(_s.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip().encode()


# brute-force guard: after 5 wrong PINs, all logins are refused for 15 minutes
FAILS: list[float] = []
LOCK_WINDOW, MAX_FAILS = 15 * 60, 5


@app.middleware("http")
async def pin_guard(request: Request, call_next):
    pin = pin_required()
    path = request.url.path
    if pin and path.startswith("/api/") and path != "/api/login":
        if not hmac.compare_digest(request.cookies.get("advisor_pin", ""), _token(pin)):
            return JSONResponse({"error": "pin"}, status_code=401)
    r = await call_next(request)
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    return r


class Login(BaseModel):
    pin: str


@app.post("/api/login")
def login(body: Login, request: Request):
    pin = pin_required()
    now = time.time()
    FAILS[:] = [t for t in FAILS if now - t < LOCK_WINDOW]
    if len(FAILS) >= MAX_FAILS:
        raise HTTPException(429, "too many wrong PINs - try again in 15 minutes")
    if pin and not hmac.compare_digest(body.pin.encode(), pin.encode()):
        FAILS.append(now)
        log(f"wrong PIN from {request.headers.get('x-forwarded-for') or request.client.host}")
        raise HTTPException(401, "wrong PIN")
    r = JSONResponse({"ok": True})
    secure = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
    r.set_cookie("advisor_pin", _token(pin), max_age=3600 * 24 * 90, httponly=True, samesite="strict", secure=secure)
    return r


@app.get("/api/state")
def state():
    if not engine.STATE.exists():
        return {"empty": True, "job": JOB["running"]}
    s = json.loads(engine.STATE.read_text(encoding="utf-8"))
    try:
        from . import news as _news
        pl = _news.load_pulse()
        s["news"] = {"updated_utc": pl.get("updated_utc"), "by_id": {
            k: {**v, "headlines": v["headlines"][:6]} for k, v in pl.get("by_id", {}).items()}}
    except Exception as e:
        log(f"news: {e}")
    for key, fn in (("model_actions", mine.build_model_actions),   # advisor's own advice
                    ("actions", engine.build_actions),              # for what you own (always fresh)
                    ("mine", mine.summary)):
        try:
            s[key] = fn(s)
        except Exception as e:
            log(f"{key}: {e}")
    s["job"] = JOB["running"]
    return s


@app.get("/api/instrument/{iid}")
def instrument(iid: str):
    f = engine.DATA / "prices" / f"{iid}.csv"
    if not f.exists():
        raise HTTPException(404, "no data yet")
    df = pd.read_csv(f, index_col="date", parse_dates=True)["close"].iloc[-400:]
    jf = engine.advisor.journal_path(iid)
    jr = pd.read_csv(jf).tail(60).to_dict(orient="records") if jf.exists() else []
    return {"id": iid, "prices": [[str(d.date()), round(float(v), 4)] for d, v in df.items()], "journal": jr}


@app.get("/api/backtest")
def backtest():
    f = engine.DATA / "backtest.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"empty": True}


@app.post("/api/news/refresh")
def news_refresh():
    run_news_job()
    return {"started": True}


class BotCheck(BaseModel):
    key: str
    done: bool


@app.get("/api/bot")
def bot_state():
    from . import bot
    return bot.summary(engine.load_cfg())


@app.post("/api/bot/check")
def bot_check(body: BotCheck):
    from . import bot
    try:
        bot.set_check(body.key, body.done)
    except KeyError:
        raise HTTPException(400, "unknown checklist item")
    return {"ok": True}


@app.get("/api/stocks")
def stocks_state():
    from . import stocks
    return stocks.load()


@app.post("/api/run/{kind}")
def run(kind: str):
    if kind not in ("daily", "check", "backtest", "stocks"):
        raise HTTPException(400, "unknown job")
    return {"started": run_job(kind), "running": JOB["running"]}


class Trade(BaseModel):
    id: str
    side: str
    units: float
    price: float
    date: str | None = None
    fee: float = 0.0


@app.get("/api/trades")
def trades_list():
    return mine.read_trades()


@app.post("/api/trades")
def trades_add(t: Trade):
    known = {i["id"] for i in engine.load_universe()}
    try:
        rec = mine.add_trade(t.id.strip().upper() if t.id.strip().upper() in known else t.id.strip(),
                             t.side, t.units, t.price, t.date, t.fee, known)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log(f"you recorded: {rec['side']} {rec['units']:g} {rec['id']} @ {rec['price']:,.2f}")
    return rec


@app.delete("/api/trades/{tid}")
def trades_delete(tid: str):
    try:
        if not mine.delete_trade(tid):
            raise HTTPException(404, "trade not found")
    except ValueError as e:
        raise HTTPException(400, str(e))
    log(f"trade {tid} removed")
    return {"ok": True}


class Cash(BaseModel):
    amount: float
    side: str = "DEPOSIT"
    date: str | None = None


@app.post("/api/cash")
def cash_add(c: Cash):
    plan = engine.load_cfg().get("plan", {})
    try:
        rec = mine.add_cash(c.amount, plan.get("currency", "USD"), float(plan.get("usd_rate", 1.0)), c.date, c.side)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log(f"you recorded: {rec['side']} {rec['units']:,.0f} {rec['currency']}")
    return rec


@app.get("/api/status")
def status():
    return {"running": JOB["running"], "last": JOB["last"], "log": list(LOG)[-40:], "public_url": TUNNEL["url"],
            "next": [{"job": j.id, "at": str(j.next_run_time)} for j in SCHED.get_jobs()] if SCHED.running else []}


class NewInstrument(BaseModel):
    symbol: str
    name: str = ""
    category: str = "Other"
    kind: str = "rank"


@app.get("/api/universe")
def universe():
    return engine.load_universe()


@app.post("/api/universe")
def add_instrument(body: NewInstrument):
    sym = body.symbol.strip().upper()
    u = engine.load_universe()
    if any(i["id"] == sym for i in u):
        raise HTTPException(400, f"{sym} is already in the list")
    try:                                   # validate the ticker exists on Yahoo
        df = fetch_yahoo(sym, (pd.Timestamp.now() - pd.Timedelta(days=400)).strftime("%Y-%m-%d"))
    except Exception as e:
        raise HTTPException(400, f"Yahoo has no data for {sym}: {e}")
    u.append({"id": sym, "name": body.name or sym, "category": body.category or "Other", "source": "yahoo",
              "symbol": sym, "kind": "watch" if body.kind == "watch" else "rank", "currency": "USD"})
    engine.save_universe(u)
    log(f"added {sym} ({len(df)} days of data). It joins the ranking at the next daily run.")
    return {"ok": True, "rows": len(df)}


@app.delete("/api/universe/{iid}")
def remove_instrument(iid: str):
    if iid == "SPY":
        raise HTTPException(400, "SPY is the market calendar and cannot be removed")
    u = engine.load_universe()
    engine.save_universe([i for i in u if i["id"] != iid])
    return {"ok": True}


# static dashboard
@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/{name}")
def static(name: str):
    f = WEB / name
    if name in ("manifest.webmanifest", "icon.svg", "icon-192.png", "icon-512.png") and f.exists():
        return FileResponse(f)
    raise HTTPException(404)



# ---------------------------------------------------------------- public link (Cloudflare quick tunnel)
# cloudflared runs as its own process and keeps running when Advisor restarts, so the link
# stays the same until the PC reboots or the tunnel drops. Advisor adopts a running tunnel.
TUNNEL = {"url": None}
TOOLS = Path(__file__).resolve().parent.parent / "tools"


def _tunnel_pids() -> list[int]:
    import subprocess, sys
    if sys.platform != "win32":
        return []
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-Process cloudflared -ErrorAction SilentlyContinue | "
                        "Where-Object { $_.Path -like '*Advisor\\tools*' } | ForEach-Object { $_.Id }"],
                       creationflags=0x08000000, capture_output=True, text=True)
    return [int(x) for x in r.stdout.split() if x.strip().isdigit()]


def _wait_pid(pid: int) -> None:
    """Blocks until the process exits (Windows); returns at once if it is already gone."""
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if h:
        k.WaitForSingleObject(h, 0xFFFFFFFF)
        k.CloseHandle(h)


def _publish(url: str) -> None:
    if url == TUNNEL["url"]:
        return
    TUNNEL["url"] = url
    (engine.DATA / "public_url.txt").write_text(url + "\n", encoding="utf-8")
    log(f"public link: {url}")
    try:
        from . import notify
        notify.send(f"🌐 Advisor dashboard link:\n{url}", engine.load_cfg())
    except Exception:
        pass


def start_tunnel(port: int) -> None:
    import re, subprocess, sys
    exe = TOOLS / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")
    if not exe.exists():
        log("public link: tools/cloudflared.exe not found - skipped")
        return
    logf, urlf = engine.DATA / "tunnel.log", engine.DATA / "public_url.txt"
    pat = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")

    def spawn() -> int:
        logf.unlink(missing_ok=True)
        args = [str(exe), "tunnel", "--no-autoupdate", "--logfile", str(logf), "--url", f"http://127.0.0.1:{port}"]
        for flags in (0x08000000 | 0x01000000, 0x08000000):   # no window, outlive Advisor if allowed
            try:
                p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=flags if sys.platform == "win32" else 0)
                break
            except OSError:
                continue
        for _ in range(60):                                       # the link appears within seconds
            time.sleep(1)
            m = pat.search(logf.read_text(encoding="utf-8", errors="replace")) if logf.exists() else None
            if m:
                _publish(m.group(0))
                break
        return p.pid

    def keep_alive():
        wait = 10
        pids = _tunnel_pids()
        if pids and urlf.exists():
            pid = pids[0]
            for extra in pids[1:]:
                subprocess.run(["taskkill", "/F", "/PID", str(extra)], capture_output=True, creationflags=0x08000000)
            _publish(urlf.read_text(encoding="utf-8").strip())
            log(f"public link: reusing the running tunnel (pid {pid})")
        else:
            for extra in pids:
                subprocess.run(["taskkill", "/F", "/PID", str(extra)], capture_output=True, creationflags=0x08000000)
            pid = spawn()
        while True:
            _wait_pid(pid) if sys.platform == "win32" else time.sleep(3600)
            TUNNEL["url"] = None
            log(f"public link dropped - restarting in {wait}s")
            time.sleep(wait)
            wait = min(wait * 2, 600)
            pid = spawn()
            if TUNNEL["url"]:
                wait = 10

    threading.Thread(target=keep_alive, daemon=True).start()


# ---------------------------------------------------------------- scheduler
SCHED = BackgroundScheduler()


def monthly_reminder() -> None:
    from . import notify
    cfg = engine.load_cfg()
    plan, url = cfg.get("plan", {}), cfg["app"].get("public_url", "")
    notify.send(f"📅 Monthly top-up: add up to {plan.get('monthly', 500):,} {plan.get('currency', 'AED')} to your "
                f"broker, then tap “+ I added money” in the Mine tab. The to-do list will tell you what to buy.\n{url}", cfg)
    log("monthly reminder sent")


def start_scheduler() -> None:
    cfg = engine.load_cfg()
    sc = cfg["schedule"]
    tz = sc.get("timezone", "Asia/Dubai")
    h, m = (int(x) for x in sc["daily_run"].split(":"))
    SCHED.add_job(lambda: run_job("daily"), "cron", hour=h, minute=m, timezone=tz, id="daily",
                  misfire_grace_time=3 * 3600, coalesce=True)
    SCHED.add_job(lambda: run_job("check"), "cron", day_of_week=sc.get("check_days", "mon-sun"),
                  hour="*", minute=int(sc.get("check_every_hour_at_minute", 5)), timezone=tz,
                  id="check", misfire_grace_time=1800, coalesce=True)
    def stocks_job():                                     # after the ETF daily run; waits if it is still busy
        for _ in range(60):
            if run_job("stocks"):
                return
            time.sleep(30)
    SCHED.add_job(stocks_job, "cron", day_of_week="tue-sat", hour=6, minute=40, timezone=tz, id="stocks",
                  misfire_grace_time=6 * 3600, coalesce=True)
    SCHED.add_job(run_news_job, "cron", hour="*/2", minute=20, timezone=tz, id="news",
                  misfire_grace_time=3600, coalesce=True)
    plan = cfg.get("plan") or {}
    if plan.get("monthly"):
        rh, rm = (int(x) for x in plan.get("reminder_time", "09:00").split(":"))
        SCHED.add_job(monthly_reminder, "cron", day=int(plan.get("reminder_day", 1)), hour=rh, minute=rm,
                      timezone=tz, id="monthly", misfire_grace_time=24 * 3600, coalesce=True)
    SCHED.add_job(lambda: run_job("backtest"), "cron", day_of_week="sun", hour=8, minute=0, timezone=tz,
                  id="backtest", misfire_grace_time=6 * 3600, coalesce=True)
    SCHED.start()
    from . import news as _news
    pl = _news.load_pulse()
    if not pl or (pd.Timestamp.now("UTC") - pd.Timestamp(pl["updated_utc"])).total_seconds() > 3 * 3600:
        threading.Timer(90, run_news_job).start()        # after the startup jobs settle
    # catch up: the PC may have been off at the scheduled time
    stale = True
    if engine.STATE.exists():
        gen = json.loads(engine.STATE.read_text(encoding="utf-8")).get("generated_utc")
        stale = not gen or (pd.Timestamp.now("UTC") - pd.Timestamp(gen)).total_seconds() > 20 * 3600
    if stale:
        log("no recent run found - running the daily job now")
        run_job("daily")
    from . import stocks as _stocks
    st_old = _stocks.load()
    if st_old.get("empty") or (pd.Timestamp.now("UTC") - pd.Timestamp(st_old["generated_utc"])).total_seconds() > 26 * 3600:
        threading.Thread(target=stocks_job, daemon=True).start()
    if not (engine.DATA / "backtest.json").exists():
        def later():
            while JOB["running"]:
                time.sleep(5)
            run_job("backtest")
        threading.Thread(target=later, daemon=True).start()


def serve() -> None:
    import sys
    import uvicorn
    if sys.stdout is None or sys.stderr is None:          # started hidden with pythonw.exe
        engine.DATA.mkdir(exist_ok=True)
        f = open(engine.DATA / "app.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = f
    cfg = engine.load_cfg()
    port = int(cfg["app"].get("port", 8000))
    import socket
    with socket.socket() as probe:                        # another copy already running?
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            log(f"Advisor is already running on port {port} - this copy exits.")
            return
    start_scheduler()
    if cfg["app"].get("public_link"):
        start_tunnel(port)
    else:                                   # a permanent link (Tailscale Funnel) replaces the quick tunnel
        import subprocess
        for pid in _tunnel_pids():
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=0x08000000)
        if cfg["app"].get("public_url"):
            TUNNEL["url"] = cfg["app"]["public_url"]
            (engine.DATA / "public_url.txt").write_text(TUNNEL["url"] + "\n", encoding="utf-8")
            log(f"public link: {TUNNEL['url']}")
    log(f"Advisor running: http://localhost:{port}  (phone: http://<this-pc-tailscale-name>:{port})")
    uvicorn.run(app, host=cfg["app"].get("host", "0.0.0.0"), port=port, log_level="warning")
