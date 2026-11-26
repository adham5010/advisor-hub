from advisor import news


def test_tone_of_headlines():
    assert news.score("Indian shares rise for fourth straight week")[0] > 0
    assert news.score("Energy stocks fall as oil prices slump")[0] < 0
    assert news.score("Fed holds rates steady")[0] == 0
    assert news.score("Stocks fail to rally despite earnings")[0] < 0        # negation flips the tone


def test_shock_words_are_flagged():
    assert news.score("Markets tumble after invasion fears")[1]
    assert not news.score("Gold edges higher")[1]


def test_bad_news_needs_a_burst_not_one_headline():
    one = {"by_id": {"XLE": {"n": 5, "mean": -0.6, "mood": "bad", "neg_24h": 1, "n_24h": 4, "shock_24h": [],
                             "headlines": [{"title": "Energy stocks fall"}]}}}
    burst = {"by_id": {"XLE": {"n": 6, "mean": -0.7, "mood": "bad", "neg_24h": 4, "n_24h": 5, "shock_24h": [],
                               "headlines": [{"title": "Energy stocks plunge"}]}}}
    assert news.bad_news(one, ["XLE"]) == {}
    assert "XLE" in news.bad_news(burst, ["XLE"])
    assert news.bad_news(burst, ["INDA"]) == {}                              # only what you own
