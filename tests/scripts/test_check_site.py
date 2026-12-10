"""The post-deploy site check: what counts as a problem, and waiting for the right release."""

import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_site.py"
spec = importlib.util.spec_from_file_location("check_site", SCRIPT)
check_site = importlib.util.module_from_spec(spec)
sys.modules["check_site"] = check_site  # dataclasses look the module up by name
spec.loader.exec_module(check_site)

Check, Reply = check_site.Check, check_site.Reply
BASE = "https://example.test"


def page(text="<html>Undertow</html>", status=200, kind="text/html; charset=utf-8", location=""):
    return Reply(status, location, kind, text.encode())


def test_a_good_page_has_no_problem():
    assert check_site.problem(Check("/", contains="Undertow"), page()) == ""


def test_wrong_status_missing_text_wrong_type_and_empty_pages_are_problems():
    assert "expected status 200, got 500" in check_site.problem(Check("/"), page(status=500))
    assert "does not contain" in check_site.problem(Check("/", contains="Basics"), page())
    assert "expected image/png" in check_site.problem(
        Check("/a.png", content_type="image/png"), page()
    )
    assert "empty" in check_site.problem(Check("/"), page(text=""))


def test_a_redirect_must_go_to_the_right_place():
    check = Check("/games", status=308, redirect_to="/pwhl/games")
    assert check_site.problem(check, page(status=308, location="/pwhl/games"), BASE) == ""
    assert check_site.problem(check, page(status=308, location=BASE + "/pwhl/games"), BASE) == ""
    assert "redirect" in check_site.problem(check, page(status=308, location="/lovb/games"), BASE)


def test_first_link_undoes_html_escaping():
    html = '<img src="/share/night/2026-12-09.png?g=1&amp;v=2">'
    assert (
        check_site.first_link(html, check_site.FOLLOW[2][1])
        == "/share/night/2026-12-09.png?g=1&v=2"
    )
    assert check_site.first_link("<p>nothing</p>", check_site.FOLLOW[0][1]) == ""


def fake_site(overrides=None):
    """A site where every check passes, unless `overrides` replaces a path's reply."""
    pages = {}
    for check in check_site.CHECKS:
        if check.redirect_to:
            pages[check.path] = page(status=check.status, location=check.redirect_to)
        elif check.status != 200:
            pages[check.path] = page(status=check.status)
        else:
            pages[check.path] = page(check.contains or "ok", kind=check.content_type)
    pages["/pwhl/games"] = page('<a href="/pwhl/games/371">game</a>')
    pages["/pwhl/games/371"] = page("a game")
    pages.update(overrides or {})
    return lambda base, path: pages[path]


def test_run_passes_on_a_healthy_site_and_follows_the_first_game():
    assert check_site.run(BASE, get=fake_site()) == []


def test_run_reports_a_broken_followed_page_and_an_unreachable_one():
    def get(base, path):
        if path == "/pwhl/records":
            raise OSError("timed out")
        return fake_site({"/pwhl/games/371": page(status=500)})(base, path)

    problems = check_site.run(BASE, get=get)
    assert len(problems) == 2
    assert any(p.startswith("/pwhl/records: could not be fetched") for p in problems)
    assert any(p.startswith("/pwhl/games/371: expected status 200, got 500") for p in problems)


def test_wait_for_returns_once_the_site_reports_the_commit():
    answers = iter(["", "aaaaaaaaaaaa", "bbbbbbbbbbbb"])

    def get(base, path):
        return page(json.dumps({"status": "ok", "commit": next(answers)}), kind="application/json")

    naps = []
    assert check_site.wait_for(BASE, "b" * 40, 60, get=get, sleep=naps.append)
    assert naps == [15, 15]


def test_wait_for_gives_up_after_the_limit():
    def get(base, path):
        return page(json.dumps({"status": "ok", "commit": "aaaaaaaaaaaa"}), kind="application/json")

    assert not check_site.wait_for(BASE, "b" * 40, 30, get=get, sleep=lambda s: None)
