"""Safety tests for the combined advisor app.   python -m pytest -q"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from advisor import portfolio as P
from advisor.data import quality

CFG = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())


def fake_frames(n=900, k=14, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2018-01-01", periods=n)
    frames, meta = {}, {}
    cats = ["US equity", "US sector", "Bonds", "Commodities", "Crypto"]
    for j in range(k):
        name = "SPY" if j == 0 else f"T{j}"
        drift = rng.normal(0.0004, 0.0004)
        c = 100 * np.exp(np.cumsum(rng.normal(drift, 0.012, n)))
        frames[name] = pd.DataFrame({"open": c, "high": c * 1.005, "low": c * 0.995, "close": c,
                                     "volume": np.full(n, 1e6), "cash_rate": np.full(n, 4.0)}, index=idx)
        meta[name] = {"id": name, "kind": "rank", "category": "US equity" if j == 0 else cats[j % 5]}
    return frames, meta


def test_no_lookahead_in_ranking():
    """The ranking at day t must not change when later data is added."""
    frames, meta = fake_frames()
    full = P.build_panel(frames, meta, CFG)
    for cut in (500, 700):
        part = P.build_panel({k: v.iloc[:cut] for k, v in frames.items()}, meta, CFG)
        t = part["close"].index[-1]
        a = P.rank_at(part, t, meta, CFG).set_index("id")[["momentum", "selected"]]
        b = P.rank_at(full, t, meta, CFG).set_index("id")[["momentum", "selected"]]
        pd.testing.assert_frame_equal(a.sort_index(), b.sort_index())


def test_portfolio_rules():
    frames, meta = fake_frames()
    p = P.build_panel(frames, meta, CFG)
    t = p["close"].index[-1]
    r = P.rank_at(p, t, meta, CFG)
    picked = r.loc[r["selected"], "id"].tolist()
    assert len(picked) <= CFG["portfolio"]["top_n"]
    cats = r.loc[r["selected"], "category"].value_counts()
    assert cats.max() <= CFG["portfolio"]["max_per_category"]
    assert cats.get("Crypto", 0) <= 1
    assert r.loc[r["selected"], "eligible"].all()
    w = P.weights_for(p, t, picked, CFG)
    assert w.sum() <= 1.0 + 1e-9                                   # never leveraged
    assert (w <= CFG["portfolio"]["max_weight"] + 1e-9).all()


def test_backtest_timing_and_costs():
    frames, meta = fake_frames(300, 3)
    p = P.build_panel(frames, meta, CFG)
    p["cash_rate"][:] = 0.0
    W = pd.DataFrame(0.0, index=p["close"].index, columns=p["close"].columns)
    W.iloc[100:, 0] = 0.5
    bt = P.run_backtest(p, W, cost_bps=10)
    r0 = p["ret"].iloc[:, 0]
    assert bt["ret"].iloc[100] == pytest.approx(0.0)                       # decided today
    assert bt["ret"].iloc[101] == pytest.approx(0.5 * r0.iloc[101] - 0.0005)  # earns tomorrow, pays cost once
    assert bt["ret"].iloc[102] == pytest.approx(0.5 * r0.iloc[102])


def test_buffer_keeps_holdings():
    frames, meta = fake_frames()
    p = P.build_panel(frames, meta, CFG)
    t = p["close"].index[-1]
    r = P.rank_at(p, t, meta, CFG)
    elig = r[r["eligible"]]["id"].tolist()
    if len(elig) > CFG["portfolio"]["top_n"]:
        weak = elig[CFG["portfolio"]["top_n"]]                    # just outside the top 10
        r2 = P.rank_at(p, t, meta, CFG, holding=[weak])
        assert weak in r2.loc[r2["selected"], "id"].tolist()


def test_crypto_quality_threshold():
    idx = pd.bdate_range("2024-01-01", periods=400)
    jumps = np.isin(np.arange(400), [50, 120, 200, 260, 330])
    df = pd.DataFrame({"close": 100 * np.cumprod(np.where(jumps, 1.15, 1.0)), "volume": 1e6}, index=idx)
    assert not quality(df, big_move=0.12)["ok"]
    assert quality(df, big_move=0.25)["ok"]


def test_rebalance_calendar():
    from advisor.engine import needs_rebalance
    j = pd.DataFrame({"date": [pd.Timestamp("2026-11-13")], "weights": ["{}"]})
    assert needs_rebalance(j, pd.Timestamp("2026-11-20"))          # next Friday
    assert not needs_rebalance(j, pd.Timestamp("2026-11-18"))      # mid-week
    assert needs_rebalance(pd.DataFrame(columns=["date", "weights"]), pd.Timestamp("2026-11-18"))  # first run
