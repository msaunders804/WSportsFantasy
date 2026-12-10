"""The PWHL basics page and its glossary."""

import re

from fastapi.testclient import TestClient

from undertow.content import glossary
from undertow.content.storylines import TIPS
from undertow.web import app as web_app

# Explanations of our own charts and methods are not hockey words; they stay on their pages.
NOT_HOCKEY_WORDS = {"first", "standouts", "flow", "momentum", "territory"}


def page():
    client = TestClient(web_app.create_app())
    response = client.get("/pwhl/basics")
    assert response.status_code == 200
    return response


def test_the_page_covers_the_game_the_standings_and_the_leagues_own_rules():
    response = page()
    text = response.text
    assert "max-age=3600" in response.headers["cache-control"]
    for heading in ("How a game works", "How you win", "The standings", "Only in the PWHL"):
        assert heading in text
    assert '<td>Win in regulation</td><td class="num">3</td>' in text
    assert '<td>Lose in overtime or a shootout</td><td class="num">1</td>' in text
    assert "Jailbreak" in text and "No Escape" in text and "Walter Cup" in text
    assert "the top four in each conference" in text
    assert 'href="https://www.thepwhl.com/en/pwhl-101"' in text  # Professor Puck
    assert "not the official rules" in text


def test_it_is_in_the_header_the_footer_and_the_front_page():
    text = page().text
    assert (
        '<a class="nav-link is-current" href="/pwhl/basics" aria-current="page">Basics</a>' in text
    )
    client = TestClient(web_app.create_app())
    assert '<a href="/pwhl/basics">New to hockey?</a>' in client.get("/about").text


def test_every_hockey_word_explained_on_a_game_page_is_in_the_glossary_with_the_same_words():
    meanings = " ".join(w.meaning for w in glossary.words())
    for key, tip in TIPS.items():
        if key in NOT_HOCKEY_WORDS:
            continue
        assert tip.split(" This is the share")[0] in meanings, key


def test_each_word_has_its_own_anchor_and_links_inside_the_page_lead_somewhere():
    text = page().text
    anchors = [w.anchor for w in glossary.words()]
    assert len(anchors) == len(set(anchors))
    ids = set(re.findall(r'id="([^"]+)"', text))
    assert set(anchors) <= ids
    for target in re.findall(r'href="#([^"]+)"', text):
        assert target in ids, target
    assert {"power-play", "offside", "icing", "jailbreak"} <= set(anchors)


def test_plain_words_only_no_betting_language():
    text = page().text.lower()
    for word in ("odds", "wager", "bet ", "betting", "parlay", "spread"):
        assert word not in text, word
