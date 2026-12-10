"""Small helpers for working with competitions (the real leagues Undertow covers)."""

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from undertow.data.models.competition import ENTITY_ID_SEQUENCE, Competition


def competition_id(session: Session, slug: str) -> int | None:
    """The id of the competition with this slug, or None if it has not been created."""
    return session.scalar(select(Competition.id).where(Competition.slug == slug))


def next_id(session: Session) -> int:
    """A fresh primary key for a season, team, player or game of any competition other than the
    PWHL. One sequence serves all four tables, so an id names one thing across them."""
    return session.scalar(text(f"SELECT nextval('{ENTITY_ID_SEQUENCE}')"))
