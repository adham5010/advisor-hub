"""Default instrument universe. Edit from the app's Settings screen, or here.

kind:
  rank   - eligible for the weekly Top-10 portfolio (USD-priced, liquid)
  watch  - tracked with its own advice but never put in the Top-10
           (other currency, or unreliable data)
"""
DEFAULT_UNIVERSE = [
    # id, name, category, source, extra
    ("SPY", "S&P 500", "US equity"), ("QQQ", "Nasdaq-100", "US equity"), ("IWM", "US small caps (Russell 2000)", "US equity"),
    ("XLK", "US Technology", "US sector"), ("XLF", "US Financials", "US sector"), ("XLE", "US Energy", "US sector"),
    ("XLV", "US Health care", "US sector"), ("XLI", "US Industrials", "US sector"), ("XLY", "US Consumer discretionary", "US sector"),
    ("XLP", "US Consumer staples", "US sector"), ("XLU", "US Utilities", "US sector"), ("XLB", "US Materials", "US sector"),
    ("XLRE", "US Real estate", "US sector"), ("XLC", "US Communication", "US sector"), ("SMH", "Semiconductors", "US sector"),
    ("EFA", "Developed ex-US", "Developed"), ("EWJ", "Japan", "Developed"), ("EWG", "Germany", "Developed"),
    ("EWU", "United Kingdom", "Developed"), ("EWC", "Canada", "Developed"), ("EWA", "Australia", "Developed"),
    ("EWL", "Switzerland", "Developed"),
    ("EEM", "Emerging markets", "Emerging"), ("INDA", "India", "Emerging"), ("MCHI", "China", "Emerging"),
    ("EWZ", "Brazil", "Emerging"), ("EWT", "Taiwan", "Emerging"), ("EWY", "South Korea", "Emerging"),
    ("EWW", "Mexico", "Emerging"), ("EZA", "South Africa", "Emerging"), ("TUR", "Turkey", "Emerging"),
    ("KSA", "Saudi Arabia", "Middle East"), ("UAE", "UAE (iShares MSCI UAE)", "Middle East"), ("QAT", "Qatar", "Middle East"),
    ("IEF", "US Treasuries 7-10y", "Bonds"), ("TLT", "US Treasuries 20y+", "Bonds"),
    ("TIP", "US inflation-linked bonds", "Bonds"), ("LQD", "US corporate bonds", "Bonds"), ("HYG", "US high-yield bonds", "Bonds"),
    ("EMB", "Emerging-market bonds", "Bonds"),
    ("VNQ", "US REITs", "Real estate"),
    ("GLD", "Gold", "Commodities"), ("SLV", "Silver", "Commodities"), ("PPLT", "Platinum", "Commodities"),
    ("CPER", "Copper", "Commodities"), ("USO", "Crude oil", "Commodities"), ("DBA", "Agriculture", "Commodities"),
    ("DBC", "Broad commodities", "Commodities"), ("URA", "Uranium miners", "Commodities"),
    ("BTC-USD", "Bitcoin", "Crypto"), ("ETH-USD", "Ethereum", "Crypto"),
]

WATCH_ONLY = [
    {"id": "GOLD_EGP", "name": "Gold in Egyptian pounds (EGX gold funds)", "category": "Egypt",
     "source": "yahoo_fx", "symbol": "GC=F", "fx": "EGP=X", "kind": "watch", "currency": "EGP"},
    {"id": "CHAE", "name": "Lunate S&P UAE ETF (DFM)", "category": "UAE local", "source": "yahoo",
     "symbol": "CHAE.AE", "kind": "watch", "currency": "AED", "follow": "UAE"},
    {"id": "CHAESHIN", "name": "Lunate S&P UAE Shariah ETF (DFM)", "category": "UAE local", "source": "yahoo",
     "symbol": "CHAESHIN.AE", "kind": "watch", "currency": "AED", "follow": "UAE"},
    {"id": "NVDA", "name": "Nvidia (single stock)", "category": "Single stock", "source": "yahoo",
     "symbol": "NVDA", "kind": "watch", "currency": "USD"},
]


def default_instruments() -> list[dict]:
    out = [{"id": t, "name": n, "category": c, "source": "yahoo", "symbol": t, "kind": "rank", "currency": "USD"}
           for t, n, c in DEFAULT_UNIVERSE]
    return out + [dict(w) for w in WATCH_ONLY]
