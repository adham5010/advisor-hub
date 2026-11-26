import pytest

from advisor import mine


@pytest.fixture(autouse=True)
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(mine, "DATA", tmp_path)
    monkeypatch.setattr(mine, "TRADES", tmp_path / "my_trades.json")


def state(holdings, instruments=(), live=None):
    return {"capital": 10000, "currency": "USD", "last_bar": "2026-11-20",
            "portfolio": {"holdings": holdings, "invested": sum(h["weight"] for h in holdings)},
            "ranking": [{"id": h["id"], "rank": n + 1} for n, h in enumerate(holdings)],
            "instruments": list(instruments), "live": live or {}}


def H(i, w, price, stop=None):
    return {"id": i, "name": i, "weight": w, "price": price, "stop": stop}


def test_average_cost_and_realised_profit():
    mine.add_trade("A", "BUY", 10, 100)
    mine.add_trade("A", "BUY", 10, 120)
    mine.add_trade("A", "SELL", 5, 130, fee=1)
    p = mine.positions(mine.read_trades())["A"]
    assert p["units"] == pytest.approx(15)
    assert p["cost"] == pytest.approx(15 * 110)
    assert p["realised"] == pytest.approx(5 * 20 - 1)


def test_cannot_sell_more_than_owned_or_unknown_ids():
    mine.add_trade("A", "BUY", 2, 10)
    with pytest.raises(ValueError):
        mine.add_trade("A", "SELL", 3, 10)
    with pytest.raises(ValueError):
        mine.add_trade("ZZZ", "BUY", 1, 10, known_ids={"A"})


def test_undoing_a_buy_that_a_sell_depends_on_is_refused():
    b = mine.add_trade("A", "BUY", 2, 10)
    mine.add_trade("A", "SELL", 2, 11)
    with pytest.raises(ValueError):
        mine.delete_trade(b["tid"])


PLAN = {"monthly": 500, "currency": "AED", "usd_rate": 3.6725, "min_trade_usd": 50}


def acts(st):
    return {x["id"]: x for x in mine.build_actions(st, PLAN)["items"]}


def model2():
    return state([H("A", 0.5, 50), H("B", 0.3, 20)])


def test_no_money_yet_means_start_with_a_deposit():
    r = mine.build_actions(model2(), PLAN)
    assert r["headline"].startswith("Start") and not any(x["action"].startswith("BUY") for x in r["items"])


def test_a_monthly_deposit_is_spent_on_the_plan_in_rank_order():
    mine.add_cash(500, "AED", 3.6725)                          # = USD 136.15
    a = acts(model2())                                         # too little for two positions of USD 50+
    assert a["A"]["action"] == "BUY" and a["A"]["amount"] == pytest.approx(500 / 3.6725 * 0.8)
    assert a["B"]["action"] == "NEXT"
    mine.add_cash(500, "AED", 3.6725)                          # second month: room for both
    mine.add_trade("A", "BUY", a["A"]["shares"], 50)
    b = acts(model2())
    assert b["B"]["action"] == "BUY" and b["B"]["amount"] >= 50
    assert mine.cash_usd(mine.read_trades()) == pytest.approx(1000 / 3.6725 - a["A"]["shares"] * 50)


def test_small_money_waits_instead_of_tiny_buys():
    mine.add_cash(200, "AED", 3.6725)                          # = USD 54, too small for a USD 50 buy at 80% invested
    r = mine.build_actions(model2(), PLAN)
    assert not any(x["action"].startswith("BUY") for x in r["items"])
    assert r["headline"].startswith("Nothing to buy yet")


def test_buys_reduce_cash_and_owned_dropped_positions_are_sold():
    mine.add_cash(1000, "AED", 3.6725)
    mine.add_trade("OLD", "BUY", 2, 30)
    assert mine.cash_usd(mine.read_trades()) == pytest.approx(1000 / 3.6725 - 60)
    a = acts(state([H("A", 0.5, 50)], [{"id": "OLD", "name": "Old", "price": 31, "kind": "rank"}]))
    assert a["OLD"]["action"] == "SELL ALL" and a["OLD"]["shares"] == pytest.approx(2)


def test_broken_stop_on_owned_position_is_urgent():
    mine.add_cash(2000, "AED", 3.6725)
    mine.add_trade("A", "BUY", 4, 50)
    r = mine.build_actions(state([H("A", 0.2, 50, stop=48)], live={"prices": {"A": 47}}), PLAN)
    assert r["items"][0]["action"] == "SELL ALL" and r["items"][0]["urgent"]
    assert r["headline"].startswith("SELL NOW")


def test_overweight_holdings_are_never_sold_just_to_rebalance():
    mine.add_cash(3000, "AED", 3.6725)
    mine.add_trade("A", "BUY", 12, 50)                         # most of the pot in A
    a = acts(model2())
    assert a["A"]["action"] == "HOLD"
    assert a["B"]["action"] == "BUY"


def test_withdrawing_more_than_cash_is_refused():
    mine.add_cash(100, "AED", 3.6725)
    with pytest.raises(ValueError):
        mine.add_cash(200, "AED", 3.6725, side="WITHDRAW")
