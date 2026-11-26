"""News scanner: collects headlines for the advisor's picks, your holdings and the market,
scores their tone with a finance word list, and keeps a daily log so we can later test
whether news actually predicts returns.

News does NOT change the advice yet. It is shown next to each pick, sent as a Telegram
warning when something you own gets a burst of bad news, and logged for testing.
"""
from __future__ import annotations

import html
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import requests

DATA = Path(__file__).resolve().parent.parent / "data" / "news"
ITEMS = DATA / "items.jsonl"
PULSE = DATA / "pulse.json"
DAILY = DATA / "daily_scores.csv"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
KEEP_DAYS = 14

# what to search for each instrument (default: its name + "market")
TOPICS = {
    "NVDA": "Nvidia stock",
    "SPY": "S&P 500 stocks", "QQQ": "Nasdaq tech stocks", "IWM": "US small cap stocks",
    "XLK": "technology stocks", "XLF": "bank stocks", "XLE": "energy stocks oil companies", "XLV": "healthcare stocks",
    "XLI": "industrial stocks", "XLY": "consumer discretionary stocks", "XLP": "consumer staples stocks",
    "XLU": "utility stocks", "XLB": "materials stocks", "XLRE": "real estate stocks REIT", "XLC": "communication services stocks",
    "SMH": "semiconductor stocks", "EFA": "international developed stock markets", "EWJ": "Japan stock market Nikkei",
    "EWG": "Germany stock market DAX", "EWU": "UK stock market FTSE", "EWC": "Canada stock market TSX",
    "EWA": "Australia stock market ASX", "EWL": "Swiss stock market SMI", "EEM": "emerging markets stocks",
    "INDA": "India stock market Sensex Nifty", "MCHI": "China stock market", "EWZ": "Brazil stock market Bovespa",
    "EWT": "Taiwan stock market", "EWY": "South Korea stock market KOSPI", "EWW": "Mexico stock market",
    "EZA": "South Africa stock market", "TUR": "Turkey stock market lira", "KSA": "Saudi stock market Tadawul",
    "UAE": "UAE stocks ADX DFM", "QAT": "Qatar stock market", "IEF": "Treasury yields bonds", "TLT": "long Treasury bonds yields",
    "TIP": "inflation TIPS", "LQD": "corporate bonds", "HYG": "high yield junk bonds", "EMB": "emerging market bonds",
    "VNQ": "US real estate REITs", "GLD": "gold price", "SLV": "silver price", "PPLT": "platinum price",
    "CPER": "copper price", "USO": "crude oil price OPEC", "DBA": "agricultural commodities prices", "DBC": "commodity prices",
    "URA": "uranium nuclear stocks", "BTC-USD": "bitcoin price", "ETH-USD": "ethereum price",
    "GOLD_EGP": "gold price Egypt pound", "CHAE": "UAE stocks ADX", "CHAESHIN": "UAE stocks Shariah",
}
MARKET_FEEDS = {
    "Federal Reserve": "https://www.federalreserve.gov/feeds/press_all.xml",
    "CNBC": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
    "MarketWatch": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "Investing.com": "https://www.investing.com/rss/news_25.rss",
}

# small finance word list (stems): tone of a headline = (positive - negative) / (positive + negative)
POS = ("rise", "rises", "rising", "rose", "gain", "gains", "rally", "rallies", "surge", "soar", "jump", "climb", "beat",
       "upgrade", "record high", "all-time high", "strong", "growth", "grows", "boost", "optimis", "recover", "rebound",
       "outperform", "bullish", "upbeat", "expand", "higher", "inflow", "buyback", "raises guidance", "tops estimates",
       "best week", "best day", "eases", "ceasefire", "deal reached", "stimulus")
NEG = ("fall", "falls", "fell", "drop", "slump", "plunge", "tumble", "slide", "sink", "sank", "miss", "downgrade",
       "weak", "loss", "losses", "fear", "recession", "crisis", "selloff", "sell-off", "rout", "bearish", "lawsuit",
       "probe", "bankrupt", "layoff", "crash", "warn", "lower", "outflow", "slowdown", "contraction", "default",
       "sanction", "tariff", "war", "attack", "invasion", "strike", "shortage", "worst", "volatil", "turmoil", "cuts forecast",
       "halt", "downturn", "slashes", "plummet", "collapse", "concern", "risk-off", "deficit")
SHOCK = ("war", "invasion", "attack", "default", "bankrupt", "crash", "collapse", "sanction", "halt", "emergency")
NEGATION = re.compile(r"\b(no|not|never|without|fails? to|didn't|doesn't|won't)\b")


def score(title: str) -> tuple[float, bool]:
    t = " " + title.lower() + " "
    pos = sum(1 for w in POS if re.search(r"\b" + re.escape(w), t))
    neg = sum(1 for w in NEG if re.search(r"\b" + re.escape(w), t))
    if NEGATION.search(t):                    # "not a recession", "fails to rally": flip
        pos, neg = neg, pos
    shock = any(re.search(r"\b" + re.escape(w), t) for w in SHOCK)
    return ((pos - neg) / (pos + neg) if pos + neg else 0.0), shock


def _rss(url: str, timeout: int = 15) -> list[dict]:
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        if not title:
            continue
        src = it.findtext("source") or ""
        if not src and " - " in title:              # Google News: "Headline - Publisher"
            title, src = title.rsplit(" - ", 1)
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc)
        except Exception:
            pub = datetime.now(timezone.utc)
        out.append({"title": title.strip(), "source": src.strip(), "link": (it.findtext("link") or "").strip(),
                    "published": pub.isoformat(timespec="minutes")})
    return out


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()[:90]


def _load() -> list[dict]:
    if not ITEMS.exists():
        return []
    return [json.loads(l) for l in ITEMS.read_text(encoding="utf-8").splitlines() if l.strip()]


def collect(ids: list[str], names: dict[str, str], log=print) -> dict:
    """Fetch headlines for `ids` (+ market feeds), store new ones, rebuild the pulse."""
    DATA.mkdir(parents=True, exist_ok=True)
    items = _load()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat()
    items = [i for i in items if i["published"] >= cutoff]
    seen = {(i["id"], _key(i["title"])) for i in items}
    new, errors = 0, []
    jobs = [(i, f"https://news.google.com/rss/search?q={quote(TOPICS.get(i, names.get(i, i) + ' market'))}"
                f"%20when:2d&hl=en-US&gl=US&ceid=US:en") for i in ids]
    jobs += [(i, f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote(i)}&region=US&lang=en-US")
             for i in ids if "_" not in i and not i.endswith(".AE") and i not in ("CHAE", "CHAESHIN")]
    jobs += [("_MARKET", u) for u in MARKET_FEEDS.values()]
    for iid, url in jobs:
        try:
            for it in _rss(url)[:25]:
                k = (iid, _key(it["title"]))
                if k in seen or it["published"] < cutoff:
                    continue
                seen.add(k)
                s, shock = score(it["title"])
                items.append({**it, "id": iid, "score": round(s, 3), "shock": shock})
                new += 1
        except Exception as e:
            errors.append(f"{iid}: {str(e)[:60]}")
        time.sleep(0.3)
    items.sort(key=lambda i: i["published"])
    ITEMS.write_text("\n".join(json.dumps(i, ensure_ascii=False) for i in items) + "\n", encoding="utf-8")
    pulse = build_pulse(items)
    log(f"news: {new} new headlines, {len(items)} kept, {len(errors)} feed errors")
    return {"new": new, "errors": errors, "pulse": pulse}


def build_pulse(items: list[dict] | None = None, hours: int = 48) -> dict:
    items = _load() if items is None else items
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    since24 = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    by: dict[str, list[dict]] = {}
    for i in items:
        if i["published"] >= since:
            by.setdefault(i["id"], []).append(i)
    out = {}
    for iid, lst in by.items():
        lst.sort(key=lambda i: i["published"], reverse=True)
        scored = [i["score"] for i in lst if i["score"] != 0]
        mean = sum(scored) / len(scored) if scored else 0.0
        last24 = [i for i in lst if i["published"] >= since24]
        neg24 = [i for i in last24 if i["score"] < 0]
        out[iid] = {"n": len(lst), "mean": round(mean, 3),
                    "mood": "good" if mean > 0.15 else "bad" if mean < -0.15 else "mixed",
                    "neg_24h": len(neg24), "n_24h": len(last24),
                    "shock_24h": [i["title"] for i in last24 if i["shock"]][:3],
                    "headlines": [{k: i[k] for k in ("title", "source", "link", "published", "score")} for i in lst[:8]]}
    pulse = {"updated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "hours": hours, "by_id": out}
    PULSE.write_text(json.dumps(pulse, ensure_ascii=False), encoding="utf-8")
    return pulse


def load_pulse() -> dict:
    return json.loads(PULSE.read_text(encoding="utf-8")) if PULSE.exists() else {}


def bad_news(pulse: dict, ids: list[str]) -> dict[str, str]:
    """Owned instruments with a burst of bad news in the last 24 hours."""
    out = {}
    for i in ids:
        p = pulse.get("by_id", {}).get(i)
        if not p:
            continue
        if p["shock_24h"]:
            out[i] = "shock headline: " + p["shock_24h"][0]
        elif p["neg_24h"] >= 3 and p["neg_24h"] >= 0.6 * max(1, p["n_24h"]) and p["mean"] < -0.3:
            out[i] = f"{p['neg_24h']} of {p['n_24h']} headlines in 24h are negative - e.g. {p['headlines'][0]['title']}"
    return out


def log_daily(day: str) -> None:
    """One row per instrument per day - the data we will use to test if news predicts returns."""
    pulse = load_pulse()
    if not pulse:
        return
    DATA.mkdir(parents=True, exist_ok=True)
    head = not DAILY.exists()
    done = set()
    if not head:
        done = {l.split(",")[0] for l in DAILY.read_text(encoding="utf-8").splitlines()[1:]}
    if day in done:
        return
    with DAILY.open("a", encoding="utf-8") as f:
        if head:
            f.write("date,id,n,mean,neg_24h,n_24h\n")
        for i, p in sorted(pulse.get("by_id", {}).items()):
            f.write(f"{day},{i},{p['n']},{p['mean']},{p['neg_24h']},{p['n_24h']}\n")
