# Advisor Hub

All four paper-trading advisors in one place:

- **Phone dashboard:** https://adham5010.github.io/advisor-hub/. Open it on your phone and choose **Add to Home Screen**. It then opens like an app.
- **Telegram:** one combined message every morning at 06:45 Dubai, plus extra messages at 16:45 and 19:45 when an advice changes or an alert fires.

| Advisor | Repo (private) |
|---|---|
| 🥇 Gold | gold-advisor |
| 🇺🇸 USA (GLD, SPY, QQQ) | etf-advisor-usa |
| 🇦🇪 UAE (iShares MSCI UAE, Lunate ETFs) | etf-advisor-uae |
| 🇪🇬 Egypt (gold in EGP) | etf-advisor-egypt |

Each advisor writes `reports/latest.json` after every run. This hub reads those files and the journals with a **read-only** token, then writes `docs/data.json` (served by GitHub Pages) and sends the Telegram message.

> This repo is public so GitHub Pages works on a free account. It holds only the advice summaries. The advisor code and journals stay in the private repos.

## One-time setup (secrets)

Add these under **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | What it is | How to get it |
|---|---|---|
| `GH_READ_TOKEN` | Read-only GitHub token | github.com → Settings → Developer settings → **Fine-grained tokens** → Generate. Resource owner: you. Repository access: **Only select repositories**: gold-advisor, etf-advisor-usa, etf-advisor-uae, etf-advisor-egypt. Permissions → Repository → **Contents: Read-only**. Expiry: up to 1 year (set a reminder). |
| `TELEGRAM_BOT_TOKEN` | Your bot's token | In Telegram, message **@BotFather** → `/newbot` → pick a name. It replies with the token. |
| `TELEGRAM_CHAT_ID` | Where to send messages | Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser. The number at `"chat":{"id": ...}` is your chat id. |

Then: **Actions** tab → *advisor-hub* → **Run workflow**. You should get the digest in Telegram within a minute.

## Message legend

🟢 enter/add · 🔵 hold · 🟠 reduce · 🔴 exit · ⚪ stay out · ⚠️data = unreliable price feed (can never be trusted)

_Paper trading only. Signal-only advisors. Not financial advice._
