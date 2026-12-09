"""The record book page, and the "new record" banner every page shows for a few days.

Read-only, no login. Everything comes from `undertow.content.records`, which works the records
out from the stored box scores; nothing here is typed in by hand.
"""

import logging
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
_failed_at = 0.0


def banner() -> dict | None:
    """The newest broken record, for the strip at the top of every page, or None.

    Called from the base template, so it must never raise and must almost never touch the
    database: it reads the cached record book, and only opens a session of its own when that
    cache has run out. After a failure it waits a minute before trying again.
    """
    global _failed_at
    book = records.cached()
    if book is None:
        if time.monotonic() - _failed_at < RETRY_SECONDS:
            return None
        try:
            from undertow.data.session import session_factory

            with session_factory()() as session:
                book = records.load(session)
        except Exception:
            _failed_at = time.monotonic()
            log.exception("records: could not load the record book for the banner")
            return None
    found = book.broken_since(datetime.now(UTC), records.ALERT_DAYS)
    if not found:
        return None
    first = found[0]
    return {
        "id": first.id,
        "text": records.headline(first),
        "href": f"/games/{first.mark.game_id}",
        "more": len(found) - 1,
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
