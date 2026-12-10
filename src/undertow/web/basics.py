"""A league's "basics" page: the sport and the league for someone who has never watched.

`/pwhl/basics`. The words are in the template (they are prose, and Megan edits them); the
glossary comes from `content/glossary.py`. No database.
"""

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

from undertow.config import get_settings
from undertow.content import glossary

CACHE = "public, max-age=3600"

router = APIRouter()


@router.get("/basics", response_class=HTMLResponse)
async def pwhl_basics(request: Request) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    response = templates.TemplateResponse(
        request,
        "basics_pwhl.html",
        {"app_name": get_settings().app_name, "groups": glossary.HOCKEY},
    )
    response.headers["Cache-Control"] = CACHE
    return response
