import numpy as np
import pandas as pd

from advisor import stocks


def _frames(n=400, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2023-01-02", periods=n)
    out = {}
    for k, (t, _, _) in enumerate(stocks.STOCKS[:30]):
        drift = 0.002 if k < 20 else -0.002          # 20 risers, 10 fallers
        c = 100 * np.exp(np.cumsum(drift + rng.normal(0, 0.01, n)))
        out[t] = pd.DataFrame({"close": c, "volume": 5e6}, index=idx)
    return out


def test_top15_rules():
    p = stocks.panel(_frames())
    rk = stocks.rank_at(p, p["close"].index[-1])
    top = rk[rk["selected"]]
    assert len(top) <= stocks.TOP_N
    assert top["eligible"].all()
    assert (top["price"] > top["sma200"]).all()           # never below the 200-day average
    assert top.groupby("sector").size().max() <= stocks.PER_SECTOR


def test_no_lookahead():
    f = _frames()
    p = stocks.panel(f)
    t = p["close"].index[-50]
    a = stocks.rank_at(p, t)
    cut = {k: v.loc[:t] for k, v in f.items()}            # data after t must not matter
    b = stocks.rank_at(stocks.panel(cut), t)
    assert a.set_index("id")["selected"].equals(b.set_index("id")["selected"].reindex(a["id"]))


def test_buffer_keeps_previous():
    p = stocks.panel(_frames())
    t = p["close"].index[-1]
    rk = stocks.rank_at(p, t)
    elig = rk[rk["eligible"]]["id"].tolist()
    if len(elig) > stocks.TOP_N:
        held = elig[stocks.TOP_N]                         # 16th: outside top 15, inside buffer
        rk2 = stocks.rank_at(p, t, prev=[held])
        assert held in rk2[rk2["selected"]]["id"].tolist()
