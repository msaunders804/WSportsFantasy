"""analytics.season_odds: weekly playoff chances per team (append-only)

A new table only; nothing existing is altered. Rows cannot be updated or deleted, and TRUNCATE is
refused while it holds rows, using the trigger functions from 0015.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-08 19:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

S = "analytics"


def upgrade() -> None:
    op.create_table(
        "season_odds",
        sa.Column("model_run_id", sa.BigInteger(), nullable=False),
        sa.Column("pro_team_id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("conference", sa.String(length=10), nullable=False),
        sa.Column("playoff_pct", sa.Float(), nullable=False),
        sa.Column("first_pct", sa.Float(), nullable=False),
        sa.Column("finish_pcts", postgresql.JSONB(), nullable=False),
        sa.Column("proj_points", sa.Float(), nullable=False),
        sa.Column("proj_points_lo", sa.Integer(), nullable=False),
        sa.Column("proj_points_hi", sa.Integer(), nullable=False),
        sa.Column("points_now", sa.Integer(), nullable=False),
        sa.Column("games_played", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_run_id"],
            [f"{S}.model_run.id"],
            name=op.f("fk_season_odds_model_run_id_model_run"),
        ),
        sa.ForeignKeyConstraint(
            ["pro_team_id"],
            ["public.pro_team.id"],
            name=op.f("fk_season_odds_pro_team_id_pro_team"),
        ),
        sa.ForeignKeyConstraint(
            ["season_id"], ["public.season.id"], name=op.f("fk_season_odds_season_id_season")
        ),
        sa.PrimaryKeyConstraint("model_run_id", "pro_team_id", name=op.f("pk_season_odds")),
        sa.CheckConstraint(
            "playoff_pct >= 0 AND playoff_pct <= 1 AND first_pct >= 0 AND first_pct <= 1",
            name=op.f("ck_season_odds_chances_in_range"),
        ),
        schema=S,
    )
    op.create_index(
        "ix_season_odds_season_id", "season_odds", ["season_id", "model_run_id"], schema=S
    )
    op.execute(
        f"CREATE TRIGGER season_odds_append_only BEFORE UPDATE OR DELETE ON {S}.season_odds FOR EACH ROW EXECUTE FUNCTION {S}.refuse_change()"
    )
    op.execute(
        f"CREATE TRIGGER season_odds_no_truncate BEFORE TRUNCATE ON {S}.season_odds FOR EACH STATEMENT EXECUTE FUNCTION {S}.refuse_truncate_with_rows()"
    )


def downgrade() -> None:
    # Dropping the table drops its triggers. This destroys stored snapshots: dev only.
    op.drop_index("ix_season_odds_season_id", table_name="season_odds", schema=S)
    op.drop_table("season_odds", schema=S)
