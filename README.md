# Advisor - one local app for everything

One Windows app that replaces the separate gold / USA / UAE / Egypt advisors:

- **Top 10 portfolio:** every week it ranks about 52 liquid instruments (world stock markets, US sectors, countries including the UAE, Saudi Arabia, India and China, bonds, gold, silver, oil, uranium, Bitcoin, Ethereum) and holds the **10 strongest** as a paper portfolio, with exact buy and sell amounts.
- **Daily advice** for every instrument, from the same tested trend rules as before (momentum, 50/200-day trend, breakout, volatility sizing, no leverage).
- **Watch list** for things that can't join the Top 10: gold in Egyptian pounds, and the Lunate DFM ETFs (flagged for unreliable data).
- **Dashboard on your phone from anywhere** through Tailscale, a free private network. Add it to your home screen and it looks like an app.
- **Optional Telegram** digest and stop-loss alerts.
- **Add any instrument** from the Settings tab: any ticker Yahoo Finance knows.

Everything runs on your PC. It never places orders.

---

## Install (10 minutes)

1. **Python 3.10 or newer:** https://www.python.org/downloads/ (tick **"Add python.exe to PATH"** in the installer).
2. Unzip this folder somewhere permanent, for example `C:\Advisor`.
3. Double-click **`start.bat`**. The first start installs packages and runs the tests (about 2 minutes). Then it opens http://localhost:8000 and downloads all instruments (about 2 more minutes).
4. Optional, recommended: right-click **`install_autostart.ps1` → Run with PowerShell**. Advisor then starts hidden every time you log in, so you don't need to keep a window open.

### Keep the PC awake at run times
The daily run is at **06:15 Dubai time** (after the US close) and a **price check every hour** (at :05) that updates live P&L and sends a Telegram alert when a holding breaks its safety stop. The hourly check never re-ranks or trades: the Top-10 is only rebuilt from daily closes, so it can't churn on intraday noise. If the PC is asleep at those times, Advisor catches up as soon as it starts. To be safe, set **Settings → System → Power → Sleep: Never** while plugged in. You can change the times in `config.json → schedule`.

## Phone access from anywhere (Tailscale, free)

1. Install **Tailscale** on the PC (https://tailscale.com/download) and on your phone (App Store / Play Store). Sign in with the **same account** on both.
2. On the PC, right-click **`allow_phone_access.ps1` → Run with PowerShell**. This opens port 8000 to your own Tailscale devices only, not to your Wi-Fi or the internet.
3. In the Tailscale app, find your PC's name (for example `desktop-ziks`). On the phone, open **`http://desktop-ziks:8000`**.
4. Choose **Share → Add to Home Screen**.

Optional extra lock: put a PIN in `config.json → app → pin` (for example `"pin": "4821"`). The app will ask for it once on each device.

## Telegram (optional)

Create a bot with **@BotFather**. Copy `secrets.env.example` to `secrets.env` and fill in the token and your chat ID (the advisor-hub README explains how). Then set `"telegram": {"enabled": true}` in `config.json` and restart. You'll get one digest after each daily run (with the buy/sell list on rebalance days) and an alert if a holding drops below its safety stop.

---

## How the Top 10 is chosen

1. **Momentum score** = the average of the 3, 6 and 12-month returns, divided by volatility. A steady riser beats a wild one with the same return.
2. **Eligible only if:** its own trend advice is positive, the price is above its 200-day average, the data feed is clean, it trades at least $2M a day, and it has at least 1 year of history.
3. **Spread out:** at most 3 per category (for example 3 US sectors), and at most 1 crypto.
4. **Sizing:** less money in more volatile picks, at most 20% in any one, and the whole portfolio sized to about 12% yearly volatility. **It never invests more than 100%.** The rest earns the T-bill rate in cash.
5. **Weekly check (Friday close):** a holding is kept while it stays in the top 20, so names hovering around 10th place don't cause constant trading.
6. If fewer than 10 instruments qualify, the rest stays in cash. That's normal in weak markets.

## Honest backtest (2006 to 2026, after 0.10% trading costs)

| Since 2016 | Per year | Sharpe | Worst fall |
|---|---|---|---|
| **Top-10 advisor** | +7.4% | 0.78 | **-15.8%** |
| S&P 500 | +13.7% | 0.81 | -33.7% |
| 60/40 stocks/bonds | +8.9% | 0.86 | -21.0% |
| Equal weight of all instruments | +11.7% | 0.85 | -30.4% |

- **It does not beat the S&P 500** in a strong US bull market like 2016 to 2026.
- **It protects in crashes:** −4% in 2008 when the S&P 500 fell 37%, and −7% in 2022 against −18%.
- I tested four rebalancing variants. All gave +6.8% to +7.4% a year, so the result is stable and not the product of one lucky setting.
- The list of instruments was chosen today, which flatters any backtest a little (survivorship bias).
- The **Reliability** tab in the app shows these numbers, updated every Sunday.

## Trust ladder (same as before)

Everything starts as **PAPER ONLY**. After 60 trading days, if the paper drawdown is better than −10% and the risk-adjusted return keeps up with the S&P 500, the status becomes **PROBATION**: real money at 10 to 25% of your planned size. After 120 days with the checks still passing, it becomes **TRUSTED**. Instruments with a dirty data feed can never pass.

## Files

```
start.bat                 start the app (first run installs everything)
install_autostart.ps1     start hidden at every Windows login
allow_phone_access.ps1    firewall rule: Tailscale devices only
config.json               schedule, capital, PIN, risk settings
secrets.env               your Telegram token (create from secrets.env.example; never share it)
advisor/                  the engine, web server and dashboard
data/                     prices, journals (your track record), state, logs - back this folder up
tests/                    safety tests (no lookahead, no leverage, costs, rebalance rules)
```

Command line, if you prefer: `.venv\Scripts\python -m advisor daily | check | backtest | serve`

_Research tool, not financial advice. Paper trading only until the trust checks say otherwise._
