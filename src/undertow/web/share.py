"""Share images and the post queue.

`/share` lists what is worth posting right now, each with its picture and a caption to copy.
It is public but unlinked and marked noindex: it holds nothing that is not already on the site.
The `.png` routes draw the pictures; pages also name them as their link-preview image.

Team logos are fetched from the league's asset host the first time a picture needs them and
kept in memory. A logo that cannot be fetched is drawn as the team code, and tests never fetch.
"""

import io
import logging
import threading
import time
from datetime import UTC, date, datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from PIL import Image
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.content import game_review, records, share, share_image
from undertow.data import get_session
from undertow.predict import read
from undertow.predict.season_sim import PLAYOFF_SPOTS
from undertow.web.games import logos_by_code

router = APIRouter()
log = logging.getLogger(__name__)
IMAGE_CACHE = "public, max-age=600"
IMAGE_SECONDS = 600
LOGO_RETRY_SECONDS = 600
LOGO_TIMEOUT = 4.0

_lock = threading.Lock()
_logos: dict[str, tuple[float, Image.Image | None]] = {}  # url -> (retry after, image)
_images: dict[str, tuple[float, bytes]] = {}


def clear_cache() -> None:
    with _lock:
        _logos.clear()
        _images.clear()


def _fetch_logo(url: str) -> Image.Image | None:
    with _lock:
        hit = _logos.get(url)
        if hit is not None and (hit[1] is not None or time.monotonic() < hit[0]):
            return hit[1]
    image = None
    try:
        got = httpx.get(url, timeout=LOGO_TIMEOUT, follow_redirects=True)
        got.raise_for_status()
        image = Image.open(io.BytesIO(got.content)).convert("RGBA")
    except Exception:
        log.warning("share: could not load logo %s", url)
    with _lock:
        _logos[url] = (time.monotonic() + LOGO_RETRY_SECONDS, image)
    return image


def load_logos(session: Session, codes: set[str]) -> share_image.Logos:
    if get_settings().environment == "test":
        return {}  # no live network in tests: every mark is drawn as its code
    urls = logos_by_code(session)
    return {code: _fetch_logo(urls[code]) for code in codes if code in urls}


def _cached(key: str, draw) -> bytes:
    """`draw()` at most once every few minutes per picture."""
    with _lock:
        hit = _images.get(key)
        if hit is not None and time.monotonic() <= hit[0]:
            return hit[1]
    data = draw()
    with _lock:
        if len(_images) > 200:
            _images.clear()
        _images[key] = (time.monotonic() + IMAGE_SECONDS, data)
    return data


def _png(data: bytes | None) -> Response:
    if data is None:
        raise HTTPException(status_code=404)
    return Response(data, media_type="image/png", headers={"Cache-Control": IMAGE_CACHE})


def _season_id() -> int | None:
    ids = get_settings().season_ids
    return ids[0] if ids else None


def _predictions_on() -> bool:
    from undertow.web.app import templates

    return bool(templates.env.globals.get("predictions_enabled"))


@router.get("/share/night/{day}.png")
async def night_png(day: str, session: Session = Depends(get_session)) -> Response:
    try:
        wanted = date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(status_code=404) from exc

    def build() -> bytes | None:
        for night, games in share.nights(session, datetime.now(UTC)):
            if night == wanted:
                lines = [share.game_line(r) for r in games]
                codes = {c for g in lines for c in (g.away_code, g.home_code)}
                label = f"{night:%A, %B} {night.day}"
                return share_image.night_image(label, lines, load_logos(session, codes))
        return None

    return _png(await run_in_threadpool(lambda: _cached(f"night-{day}", build)))


@router.get("/share/playoff-race.png")
async def race_png(session: Session = Depends(get_session)) -> Response:
    if not _predictions_on():
        raise HTTPException(status_code=404)

    def build() -> bytes | None:
        season_id = _season_id()
        race = read.playoff_race(session, season_id) if season_id else None
        if race is None:
            return None
        made = game_review.eastern(race.made_at).date()
        stamp = f"Chances updated {made:%A, %B} {made.day}"
        logos = load_logos(session, {r.code for r in race.rows})
        return share_image.race_image(stamp, share.race_lines(race), PLAYOFF_SPOTS, logos)

    return _png(await run_in_threadpool(lambda: _cached("race", build)))


@router.get("/share/record/{game_id}.png")
async def record_png(game_id: int, session: Session = Depends(get_session)) -> Response:
    def build() -> bytes | None:
        # Any game that broke a record, however long ago, so an old post's picture still loads.
        events = [e for e in records.load(session).for_game(game_id) if e.broke]
        if not events:
            return None
        events.sort(key=lambda e: (e.mark.player_id is not None, records.ORDER[e.mark.key]))
        lead, rest = events[0], events[1:]
        m = lead.mark
        return share_image.record_image(
            m.team_code,
            m.value,
            lead.definition.unit,
            records.sentence(lead),
            [share.also_line(e) for e in rest],
            f"{m.day:%A}, {m.day_text}",
            load_logos(session, {m.team_code}),
        )

    return _png(await run_in_threadpool(lambda: _cached(f"record-{game_id}", build)))


@router.get("/share/og/game/{game_id}.png")
async def game_preview_png(game_id: int, session: Session = Depends(get_session)) -> Response:
    def build() -> bytes | None:
        r = game_review.get_review(session, game_id)
        if r is None:
            return None
        return share_image.wide_image(
            f"Game in Review · {r.day}",
            r.headline,
            r.top_storyline.sentence if r.top_storyline else "",
            (r.away.code, r.home.code),
            load_logos(session, {r.away.code, r.home.code}),
        )

    return _png(await run_in_threadpool(lambda: _cached(f"og-game-{game_id}", build)))


@router.get("/share/og/{page}.png")
async def page_preview_png(page: str) -> Response:
    cards = {
        "playoff-race": (
            "Playoff race",
            "Who's on track for the playoffs?",
            "Every PWHL team's chance of making it, updated each Monday.",
        ),
        "records": (
            "Record book",
            "Has that ever happened before?",
            "The PWHL's single-game records, and the nights they were broken.",
        ),
        "site": (
            "PWHL, in plain words",
            "Scores, stories and stats for every game",
            "By women, for women's hockey fans. New here? You're who we built this for.",
        ),
    }
    if page not in cards:
        raise HTTPException(status_code=404)
    data = _cached(f"og-{page}", lambda: share_image.wide_image(*cards[page]))
    return _png(data)


@router.get("/share", response_class=HTMLResponse)
async def share_page(request: Request, session: Session = Depends(get_session)) -> Response:
    from undertow.web.app import templates

    settings = get_settings()
    base = settings.base_url.rstrip("/")

    def build():
        season_id = _season_id() if _predictions_on() else None
        return share.queue(session, season_id, base)

    posts = await run_in_threadpool(build)
    response = templates.TemplateResponse(
        request, "share.html", {"app_name": settings.app_name, "posts": posts}
    )
    response.headers["Cache-Control"] = "private, max-age=60"
    return response
