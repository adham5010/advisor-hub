import json

import pandas as pd

from advisor import bot


def test_checklist_and_stage(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "DIR", tmp_path)
    monkeypatch.setattr(bot, "STATE", tmp_path / "state.json")
    assert bot.stage(bot.load_state()) == 0
    bot.set_check("kyc", True)
    assert bot.stage(bot.load_state()) == 0            # Stage 1 only after the owner says "start"
    bot.set_check("start", True)
    assert bot.stage(bot.load_state()) == 1
    try:
        bot.set_check("withdraw_money", True)
        assert False, "unknown items must be refused"
    except KeyError:
        pass


def test_cost_filter_math(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "DIR", tmp_path)
    monkeypatch.setattr(bot, "FEAS", tmp_path / "f.json")
    idx = pd.date_range("2026-01-01", periods=100, freq="h", tz="UTC")
    df = pd.DataFrame({"open": 100.0, "high": 101, "low": 99, "close": 100.5}, index=idx)
    df.iloc[0, df.columns.get_loc("close")] = 113.0      # one 13% candle
    monkeypatch.setattr(bot, "_candles", lambda *a: df)
    f = bot.feasibility({"bot": {"instruments": ["BTC-USD"]}}, max_age_h=0)
    assert abs(f["need"] - 0.12) < 1e-9 and abs(f["need_plain"] - 0.06) < 1e-9
    r = f["rows"][0]
    assert abs(r["share_need"] - 0.01) < 1e-9          # only the 13% candle clears 12%
    assert r["share_cost"] == 0.01
