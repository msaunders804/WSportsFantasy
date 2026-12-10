"""Site-wide tables that belong to no one league: stored feed responses, the worker's job log
and the record of social posts."""

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from undertow.data import Base


class RawSnapshot(Base):
    """Bronze layer: every distinct response body, so we can reprocess without refetching."""

    __tablename__ = "raw_snapshot"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(30), default="hockeytech")
    url: Mapped[str] = mapped_column(String(500))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict | list] = mapped_column(JSONB)

    __table_args__ = (Index("ix_raw_snapshot_url_fetched_at", "url", "fetched_at"),)


class JobRun(Base):
    """One row per worker job execution; feeds the health page and failure alerts."""

    __tablename__ = "job_run"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(50))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    detail: Mapped[str] = mapped_column(Text, default="")

    __table_args__ = (Index("ix_job_run_job_started_at", "job", "started_at"),)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SocialPost(Base):
    """One row per social post the worker has sent, previewed or failed to send, so nothing goes
    out twice. Written only by `undertow.content.social_job`. `key` is the post's own stable
    name (`night-2026-12-08`, `record-371`, `race-2026-12-14`)."""

    __tablename__ = "social_post"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(30))  # facebook / facebook-preview
    key: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))  # posted / preview / failed / alert
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    external_id: Mapped[str] = mapped_column(String(100), default="")
    caption: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (UniqueConstraint("channel", "key", name="uq_social_post_channel_key"),)
