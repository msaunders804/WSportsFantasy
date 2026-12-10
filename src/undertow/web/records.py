"""The record book page, and the "new record" banner every page shows for a few days.

Read-only, no login. Everything comes from `undertow.content.records`, which works the records
out from the stored box scores; nothing here is typed in by hand.
"""

import logging
import threading
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.content import records
from undertow.data import get_session
from undertow.web.games import logos_by_code

router = APIRouter()
log = logging.getLogger(__name__)
CACHE = "public, max-age=300"
RETRY_SECONDS = 60
_refresh_lock = threading.Lock()
_failed_at = 0.0


def refresh_book() -> None:
    """Read the record book again with a session of its own. Never raises."""
    global _failed_at
    try:
        from undertow.data.session import session_factory

        with session_factory()() as session:
            records.refresh(session)
    except Exception:
        _failed_at = time.monotonic()
        log.exception("records: could not refresh the record book for the banner")


def _refresh_in_background() -> None:
    """Start one refresh on a thread of its own, unless one is running, one failed in the last
    minute, or this is a test run."""
    if get_settings().environment == "test" or time.monotonic() - _failed_at < RETRY_SECONDS:
        return
    if not _refresh_lock.acquire(blocking=False):
        return

    def run() -> None:
        try:
            refresh_book()
        finally:
            _refresh_lock.release()

    threading.Thread(target=run, name="record-book-refresh", daemon=True).start()


def banner() -> dict | None:
    """The newest broken record, for the strip at the top of every page, or None.

    Called from the base template, which async routes render on the event loop, so it never
    touches the database and never raises. It reads whatever record book is in memory, even one
    a few minutes stale, and when that book is stale or missing it asks for a fresh one on a
    background thread for the next page to use.
    """
    book, fresh = records.peek()
    if not fresh:
        _refresh_in_background()
    if book is None:
        return None
    found = book.broken_since(datetime.now(UTC), records.ALERT_DAYS)
    if not found:
        return None
    first = found[0]
    return {
        "id": first.id,
        "text": records.headline(first),
        "href": f"/pwhl/games/{first.mark.game_id}",
        "more": len(found) - 1,
        "league": "PWHL",
    }


@router.get("/records", response_class=HTMLResponse)
async def records_page(request: Request, session: Session = Depends(get_session)) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    def build():
        return records.load(session), logos_by_code(session)

    book, logos = await run_in_threadpool(build)
    recent = book.broken_since(datetime.now(UTC), records.RECENT_DAYS)
    response = templates.TemplateResponse(
        request,
        "records.html",
        {
            "app_name": get_settings().app_name,
            "book": book,
            "recent": recent,
            "logos": logos,
            "sentence": records.sentence,
            "tip": records.TIP,
        },
    )
    response.headers["Cache-Control"] = CACHE
    return response
