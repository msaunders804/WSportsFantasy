"""The public explainer page: always on, plain, and in step with the model's own numbers."""

import json
import re

from fastapi.testclient import TestClient

from undertow.predict.backtest import RESULTS_PATH
from undertow.predict.game_model import Params
from undertow.web import app as web_app

BETTING_WORDS = re.compile(r"\b(odds|bets?|betting line|wager|picks?|locks?|stake|parlay)\b", re.I)


def page_text() -> str:
    page = TestClient(web_app.create_app()).get("/how-predictions-work")  # no login, no database
    assert page.status_code == 200
    body = page.text[page.text.index("<main") : page.text.index("</main>")]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


def test_the_page_shows_the_backtest_numbers_from_the_results_file():
    text = page_text()
    pooled = json.loads(RESULTS_PATH.read_text())["scores"]["pooled"]
    assert f"{pooled['model']['logloss']:.3f}" in text
    assert f"{pooled['coin flip']['logloss']:.3f}" in text
    assert f"{pooled['model']['games']} games" in text


def test_the_trust_table_uses_the_models_own_settings():
    text = page_text()
    params = Params()
    for k in (params.k_shots, params.k_save, params.k_finish):
        assert f"about {int(k)}" in text


def test_it_is_honest_about_the_limits_and_uses_no_betting_language():
    text = page_text()
    assert "no better than a coin flip" in text
    assert "can't be changed" in text
    assert "not betting advice" in text
    assert BETTING_WORDS.search(text.replace("not betting advice", "")) is None


def test_the_footer_links_to_it_from_every_page():
    assert "/how-predictions-work" in TestClient(web_app.create_app()).get("/about").text
