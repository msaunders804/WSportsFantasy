"""Pages for accounts and leagues: register, log in, join by invite link, league setup."""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from undertow import notify
from undertow.config import get_settings
from undertow.data import get_session
from undertow.data.models import FantasyTeam, League, LeagueMember, LeagueSettings, Season, User
from undertow.data.models.competition import PWHL_ID
from undertow.data.session import session_factory
from undertow.fantasy import auth, draft_time, home, league_rules, leagues, onboarding
from undertow.fantasy.league_rules import INT_LIMITS
from undertow.web import security
from undertow.web.ratelimit import RateLimiter

logger = logging.getLogger(__name__)
router = APIRouter()
login_ip_limiter = RateLimiter(max_events=20, window_seconds=600)
login_email_limiter = RateLimiter(max_events=5, window_seconds=600)
register_limiter = RateLimiter(max_events=5, window_seconds=600)
join_limiter = RateLimiter(max_events=20, window_seconds=600)
league_register_limiter = RateLimiter(max_events=5, window_seconds=3600)
invite_limiter = RateLimiter(max_events=10, window_seconds=3600)
forgot_ip_limiter = RateLimiter(max_events=5, window_seconds=600)
forgot_email_limiter = RateLimiter(max_events=3, window_seconds=3600)
set_password_limiter = RateLimiter(max_events=10, window_seconds=600)

SETTING_LABELS = {
    "roster_f": "Forward slots",
    "roster_d": "Defender slots",
    "roster_util": "Flex (F or D) slots",
    "roster_g": "Goalie slots",
    "roster_bench": "Bench slots",
    "roster_ir": "Injured reserve slots",
    "max_goalies": "Most goalies on a roster",
    "waiver_hours": "Waiver period (hours)",
    "trade_review_hours": "Trade review (hours)",
    "trade_deadline_week": "Trade deadline (end of week)",
    "regular_season_weeks": "Regular season weeks",
    "playoff_teams": "Teams in the playoffs",
}


def client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def page(
    request: Request, template: str, status_code: int = 200, private: bool = False, **context
) -> Response:
    """Render a template with the CSRF token and app name filled in, and set the CSRF cookie."""
    from undertow.web.app import templates  # the app's shared Jinja environment

    settings = get_settings()
    context = {
        "app_name": settings.app_name,
        "csrf_token": security.csrf_token(request),
        **context,
    }
    response = templates.TemplateResponse(request, template, context, status_code=status_code)
    security.attach_csrf_cookie(request, response)
    if private:
        # The address holds a one-time secret: keep it out of Referer headers and caches.
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
    return response


def redirect(url: str, user_token: str | None = None) -> Response:
    response = RedirectResponse(url, status_code=303)
    if user_token:
        security.set_cookie(
            response, security.SESSION_COOKIE, user_token, max_age=auth.SESSION_DAYS * 86400
        )
    return response


def check_csrf(request: Request, form: dict[str, str]) -> None:
    if not security.csrf_ok(request, form.get("csrf", "")):
        raise HTTPException(status_code=403, detail="Your session expired. Reload and try again.")


# ---- accounts ----


@router.get("/register", response_class=HTMLResponse)
def register_form(request: Request, user: User | None = Depends(security.optional_user)):
    if user:
        return redirect("/home")
    return page(
        request,
        "account/register.html",
        form={},
        errors={},
        next=request.query_params.get("next", ""),
    )


@router.post("/register")
async def register(request: Request, session: Session = Depends(get_session)) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    next_url = security.safe_next(form.get("next", ""))
    if not register_limiter.allow(client_key(request)):
        return page(
            request,
            "account/register.html",
            429,
            form=form,
            next=next_url,
            errors={"form": "Too many attempts. Please wait a few minutes."},
        )
    result = await run_in_threadpool(
        auth.register_user,
        session,
        email=form.get("email", ""),
        display_name=form.get("display_name", ""),
        password=form.get("password", ""),
    )
    if result.user is None:
        return page(
            request, "account/register.html", 422, form=form, errors=result.errors, next=next_url
        )
    token = await run_in_threadpool(auth.create_session, session, result.user)
    return redirect(next_url, token)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, user: User | None = Depends(security.optional_user)):
    if user:
        return redirect("/home")
    return page(
        request, "account/login.html", form={}, errors={}, next=request.query_params.get("next", "")
    )


@router.post("/login")
async def login(request: Request, session: Session = Depends(get_session)) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    next_url = security.safe_next(form.get("next", ""))
    email = auth.normalize_email(form.get("email", ""))
    if not (login_ip_limiter.allow(client_key(request)) and login_email_limiter.allow(email)):
        return page(
            request,
            "account/login.html",
            429,
            form=form,
            next=next_url,
            errors={"form": "Too many attempts. Please wait a few minutes."},
        )
    user = await run_in_threadpool(auth.authenticate, session, email, form.get("password", ""))
    if user is None:
        return page(
            request,
            "account/login.html",
            401,
            form=form,
            next=next_url,
            errors={"form": "That email and password do not match."},
        )
    token = await run_in_threadpool(auth.create_session, session, user)
    return redirect(next_url, token)


@router.post("/logout")
async def logout(request: Request, session: Session = Depends(get_session)) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    token = request.cookies.get(security.SESSION_COOKIE, "")
    if token:
        await run_in_threadpool(auth.end_session, session, token)
    response = redirect("/")
    response.delete_cookie(security.SESSION_COOKIE, path="/")
    return response


# ---- set or reset a password from an emailed link ----


def set_password_page(request, token: str, status_code: int = 200, errors=None) -> Response:
    return page(
        request,
        "account/set_password.html",
        status_code,
        private=True,
        token=token,
        errors=errors or {},
    )


@router.get("/account/set-password", response_class=HTMLResponse)
def set_password_form(
    request: Request, token: str = "", session: Session = Depends(get_session)
) -> Response:
    if not auth.token_is_valid(session, token):
        return page(request, "account/link_expired.html", 410, private=True)
    return set_password_page(request, token)


@router.post("/account/set-password")
async def set_password(request: Request, session: Session = Depends(get_session)) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    token = form.get("token", "")
    if not set_password_limiter.allow(client_key(request)):
        return set_password_page(
            request, token, 429, {"form": "Too many attempts. Please wait a few minutes."}
        )
    user, problem = await run_in_threadpool(
        auth.set_password_with_token, session, token, form.get("password", "")
    )
    if user is None and problem == auth.LINK_EXPIRED:
        return page(request, "account/link_expired.html", 410, private=True)
    if user is None:
        return set_password_page(request, token, 422, {"password": problem})
    session_token = await run_in_threadpool(auth.create_session, session, user)
    return redirect("/home", session_token)


def send_link_in_background(email: str) -> None:
    """Runs after the response, so how long the page takes does not depend on whether the email
    has an account."""
    try:
        with session_factory()() as session:
            onboarding.send_password_link(session, get_settings(), email)
    except Exception:
        logger.exception("Could not send a password link")


@router.get("/password/forgot", response_class=HTMLResponse)
def forgot_form(request: Request) -> Response:
    return page(request, "account/forgot.html", form={}, errors={}, sent=False)


@router.post("/password/forgot")
async def forgot(request: Request, background: BackgroundTasks) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    email = auth.normalize_email(form.get("email", ""))
    if auth.validate_email(email):
        return page(
            request,
            "account/forgot.html",
            422,
            form=form,
            sent=False,
            errors={"email": "Enter a valid email address."},
        )
    if not forgot_ip_limiter.allow(client_key(request)):
        return page(
            request,
            "account/forgot.html",
            429,
            form=form,
            sent=False,
            errors={"form": "Too many requests. Please wait a few minutes."},
        )
    # Same answer whether or not the email has an account. A per-email limit stops anyone using
    # this to flood a person's inbox, and it is silent for the same reason.
    if forgot_email_limiter.allow(email):
        background.add_task(send_link_in_background, email)
    return page(request, "account/forgot.html", form={}, errors={}, sent=True)


# ---- the member's own page ----


def share_url() -> str:
    """The link members send to friends: the fantasy sign-up page."""
    return get_settings().base_url.rstrip("/") + "/fantasy"


@router.get("/home", response_class=HTMLResponse)
def my_home(
    request: Request,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
):
    """A member's home: their league if they have one, otherwise where things stand."""
    current = home.pick(leagues.leagues_for_user(session, user))
    context: dict = {"user": user, "home": current, "share_url": share_url()}
    if current.league is not None:
        context["teams"] = league_teams(session, current.league.id)
        context["manager"] = leagues.can_manage(session, user, current.league.id)
        context |= draft_time_context(current.league)
    return page(request, "account/home.html", **context)


@router.get("/account", response_class=HTMLResponse)
def my_account(request: Request, user: User = Depends(security.require_user)):
    return page(request, "account/account.html", user=user, share_url=share_url())


# ---- leagues ----


@router.get("/leagues", response_class=HTMLResponse)
def my_leagues(
    request: Request,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
):
    return page(
        request, "account/leagues.html", user=user, rows=leagues.leagues_for_user(session, user)
    )


def current_season_id(session: Session) -> int | None:
    return session.scalar(
        select(Season.id)
        .where(Season.is_current, Season.competition_id == PWHL_ID)
        .order_by(Season.id.desc())
    )


@router.get("/leagues/new", response_class=HTMLResponse)
def new_league_form(request: Request, user: User = Depends(security.require_user)):
    return page(
        request,
        "account/league_new.html",
        user=user,
        form={"size": "10", "kind": "private"},
        errors={},
    )


@router.post("/leagues/new")
async def new_league(
    request: Request,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
) -> Response:
    """Any member registers a private league and becomes its commissioner. Staff can instead
    create a house league (kind=house, the default for staff), which they do not join."""
    form = await security.read_form(request)
    check_csrf(request, form)
    house = user.is_admin and form.get("kind", "house") == "house"
    if not league_register_limiter.allow(f"user:{user.id}"):
        return page(
            request,
            "account/league_new.html",
            429,
            user=user,
            form=form,
            errors={"form": "Too many attempts. Please wait a while and try again."},
        )
    season_id = await run_in_threadpool(current_season_id, session)
    try:
        if season_id is None:
            raise leagues.LeagueError("No current season is loaded yet. Please try again soon.")
        size = int(form.get("size", ""))
        if house:
            league, _ = await run_in_threadpool(
                leagues.create_league,
                session,
                user,
                name=form.get("name", ""),
                season_id=season_id,
                size=size,
            )
        else:
            league, _ = await run_in_threadpool(
                lambda: leagues.register_league(
                    session,
                    user,
                    name=form.get("name", ""),
                    season_id=season_id,
                    size=size,
                    team_name=form.get("team_name", ""),
                )
            )
    except ValueError:
        return page(
            request,
            "account/league_new.html",
            422,
            user=user,
            form=form,
            errors={"size": "Enter the number of teams."},
        )
    except leagues.LeagueError as exc:
        return page(
            request, "account/league_new.html", 422, user=user, form=form, errors={"form": str(exc)}
        )
    return redirect(f"/leagues/{league.id}")


def league_teams(session: Session, league_id: int):
    """(team, manager name, role, user id) for every team in a league, in join order."""
    return session.execute(
        select(FantasyTeam, User.display_name, LeagueMember.role, User.id)
        .join(User, User.id == FantasyTeam.owner_id)
        .join(
            LeagueMember,
            (LeagueMember.league_id == FantasyTeam.league_id) & (LeagueMember.user_id == User.id),
        )
        .where(FantasyTeam.league_id == league_id)
        .order_by(FantasyTeam.created_at)
    ).all()


def draft_time_context(league: League) -> dict:
    """The draft time as members see it: Eastern text, a countdown, and the UTC moment."""
    if league.draft_at is None:
        return {"draft_at": None}
    count = draft_time.countdown(league.draft_at, datetime.now(UTC))
    return {
        "draft_at": league.draft_at,
        "draft_at_iso": league.draft_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "draft_at_text": draft_time.format_in_zone(league.draft_at),
        "draft_countdown": count.text,
        "draft_started": count.started,
    }


def league_context(session: Session, user: User, league_id: int) -> dict:
    league = session.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404)
    try:
        leagues.require_member(session, user, league_id)
    except leagues.PermissionDenied as exc:
        raise HTTPException(status_code=404) from exc  # do not reveal that the league exists
    settings_row = session.get(LeagueSettings, league_id)
    data = leagues.settings_data(settings_row)
    validation = league_rules.validate_settings(
        league.size, data, active_pool=leagues.active_player_pool(session) or None
    )
    teams = league_teams(session, league_id)
    manager = leagues.can_manage(session, user, league_id)
    return {
        "user": user,
        "league": league,
        "settings": data,
        "limits": INT_LIMITS,
        "labels": SETTING_LABELS,
        "teams": teams,
        "warnings": validation.warnings,
        "manager": manager,
        "editable": manager and league.status == "setup",
        "invite_url": f"{get_settings().base_url.rstrip('/')}/join/{league.invite_code}"
        if manager
        else "",
        "errors": {},
        "saved": False,
        "seats_open": leagues.seats_open(session, league),
        "is_private": league.kind == "private",
        "invites": leagues.invites_for_league(session, league_id) if manager else [],
        "invite_notice": None,
        "zones": draft_time.ZONES,
        "draft_input": draft_time.to_local_input(league.draft_at),
        **draft_time_context(league),
    }


@router.get("/leagues/{league_id}", response_class=HTMLResponse)
def league_page(
    request: Request,
    league_id: int,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
):
    return page(request, "account/league.html", **league_context(session, user, league_id))


@router.post("/leagues/{league_id}/settings")
async def league_settings(
    request: Request,
    league_id: int,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    context = await run_in_threadpool(league_context, session, user, league_id)
    try:
        changes = {name: int(form[name]) for name in INT_LIMITS if name in form}
    except ValueError:
        context["errors"] = {"form": "Every setting must be a whole number."}
        return page(request, "account/league.html", 422, **context)
    try:
        await run_in_threadpool(leagues.update_settings, session, user, league_id, changes)
    except leagues.PermissionDenied as exc:
        raise HTTPException(status_code=403) from exc
    except leagues.LeagueError as exc:
        context["errors"] = {"form": str(exc)}
        return page(request, "account/league.html", 422, **context)
    session.expire_all()
    context = await run_in_threadpool(league_context, session, user, league_id)
    context["saved"] = True
    return page(request, "account/league.html", **context)


def send_invite_emails(emails: list[str], inviter: str, league_name: str, code: str) -> None:
    """Runs after the response. One email per new invite; a failure never reaches the page."""
    settings = get_settings()
    for email in emails:
        try:
            notify.send_league_invite_email(settings, email, inviter, league_name, code)
        except Exception:
            logger.exception("Could not send a league invite")


@router.post("/leagues/{league_id}/invites")
async def league_invites(
    request: Request,
    league_id: int,
    background: BackgroundTasks,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
) -> Response:
    """Commissioner emails invites to friends. The link they receive is the league's invite link."""
    form = await security.read_form(request)
    check_csrf(request, form)
    context = await run_in_threadpool(league_context, session, user, league_id)
    if not invite_limiter.allow(f"user:{user.id}"):
        context["errors"] = {"invite": "Too many invites for now. Please wait a while."}
        return page(request, "account/league.html", 429, **context)
    try:
        result = await run_in_threadpool(
            leagues.invite_by_email,
            session,
            user,
            league_id,
            leagues.parse_emails(form.get("emails", "")),
        )
    except leagues.PermissionDenied as exc:
        raise HTTPException(status_code=403) from exc
    except leagues.LeagueError as exc:
        context["errors"] = {"invite": str(exc)}
        return page(request, "account/league.html", 422, **context)
    league = context["league"]
    background.add_task(
        send_invite_emails, result.new, user.display_name, league.name, league.invite_code
    )
    session.expire_all()
    context = await run_in_threadpool(league_context, session, user, league_id)
    sent = f"Invited {len(result.new)}." if result.new else "No new invites."
    skipped = "".join(f" {email}: {why}." for email, why in result.skipped.items())
    context["invite_notice"] = (sent + skipped).strip()
    return page(request, "account/league.html", **context)


@router.post("/leagues/{league_id}/roles")
async def league_roles(
    request: Request,
    league_id: int,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
) -> Response:
    """Staff only: make a member the commissioner or co-commissioner."""
    form = await security.read_form(request)
    check_csrf(request, form)
    if not user.is_admin:
        raise HTTPException(status_code=403)
    try:
        await run_in_threadpool(
            leagues.set_role,
            session,
            user,
            league_id,
            int(form.get("user_id", "")),
            form.get("role", ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422) from exc
    except leagues.LeagueError as exc:
        context = await run_in_threadpool(league_context, session, user, league_id)
        context["errors"] = {"form": str(exc)}
        return page(request, "account/league.html", 422, **context)
    return redirect(f"/leagues/{league_id}")


@router.post("/leagues/{league_id}/draft-time")
async def league_draft_time(
    request: Request,
    league_id: int,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    context = await run_in_threadpool(league_context, session, user, league_id)
    try:
        moment = draft_time.parse_local(form.get("draft_at", ""), form.get("zone", ""))
        await run_in_threadpool(leagues.set_draft_time, session, user, league_id, moment)
    except leagues.PermissionDenied as exc:
        raise HTTPException(status_code=403) from exc
    except (ValueError, leagues.LeagueError) as exc:
        context["errors"] = {"draft": str(exc)}
        return page(request, "account/league.html", 422, **context)
    session.expire_all()
    context = await run_in_threadpool(league_context, session, user, league_id)
    context["saved"] = True
    return page(request, "account/league.html", **context)


# ---- joining by invite link ----


@router.get("/join/{code}", response_class=HTMLResponse)
def join_form(
    request: Request,
    code: str,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
):
    league = session.scalar(select(League).where(League.invite_code == code))
    if league is None:
        raise HTTPException(status_code=404)
    return page(
        request, "account/join.html", user=user, league=league, code=code, form={}, errors={}
    )


@router.post("/join/{code}")
async def join(
    request: Request,
    code: str,
    user: User = Depends(security.require_user),
    session: Session = Depends(get_session),
) -> Response:
    form = await security.read_form(request)
    check_csrf(request, form)
    league = await run_in_threadpool(
        lambda: session.scalar(select(League).where(League.invite_code == code))
    )
    if league is None or not join_limiter.allow(client_key(request)):
        raise HTTPException(status_code=404)
    try:
        team = await run_in_threadpool(
            leagues.join_league, session, user, code, form.get("team_name", "")
        )
    except leagues.LeagueError as exc:
        return page(
            request,
            "account/join.html",
            422,
            user=user,
            league=league,
            code=code,
            form=form,
            errors={"form": str(exc)},
        )
    return redirect(f"/leagues/{team.league_id}")
