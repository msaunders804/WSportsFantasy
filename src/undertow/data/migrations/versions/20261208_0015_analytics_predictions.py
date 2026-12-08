"""analytics schema: model runs, team ratings, game predictions (append-only)

New schema and new tables only; nothing existing is altered. Integrity is enforced by triggers:
- a prediction's `made_at` is always the database clock, and the insert is refused once the game
  has started (start time reached, or the game is no longer `scheduled`);
- predictions and ratings cannot be updated or deleted; a run can only be (un)published or noted;
- TRUNCATE is refused while a table holds rows.
The table owner can still disable triggers; a separate insert-only role is the documented
follow-up (docs/decisions.md, 2026-12-08).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-08 13:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

S = "analytics"
PROB_COLS = ("p_home_reg_win", "p_home_ot_so_win", "p_away_ot_so_win", "p_away_reg_win")


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {S}")
    op.create_table(
        "model_run",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("model_name", sa.String(length=50), nullable=False),
        sa.Column("model_version", sa.String(length=20), nullable=False),
        sa.Column("code_ref", sa.String(length=64), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("data_through", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("notes", sa.Text(), server_default="", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_run")),
        schema=S,
    )
    op.create_table(
        "team_rating",
        sa.Column("model_run_id", sa.BigInteger(), nullable=False),
        sa.Column("pro_team_id", sa.Integer(), nullable=False),
        sa.Column("attack", sa.Float(), nullable=False),
        sa.Column("defense", sa.Float(), nullable=False),
        sa.Column("rating_sd", sa.Float(), nullable=False),
        sa.Column("games_played", sa.Integer(), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_run_id"],
            [f"{S}.model_run.id"],
            name=op.f("fk_team_rating_model_run_id_model_run"),
        ),
        sa.ForeignKeyConstraint(
            ["pro_team_id"],
            ["public.pro_team.id"],
            name=op.f("fk_team_rating_pro_team_id_pro_team"),
        ),
        sa.PrimaryKeyConstraint("model_run_id", "pro_team_id", name=op.f("pk_team_rating")),
        schema=S,
    )
    op.create_table(
        "game_prediction",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("model_run_id", sa.BigInteger(), nullable=False),
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column(
            "made_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *[sa.Column(c, sa.Float(), nullable=False) for c in PROB_COLS],
        sa.Column("exp_goals_home", sa.Float(), nullable=False),
        sa.Column("exp_goals_away", sa.Float(), nullable=False),
        sa.Column("p_home_win_lo", sa.Float(), nullable=False),
        sa.Column("p_home_win_hi", sa.Float(), nullable=False),
        sa.Column("top_scores", postgresql.JSONB(), nullable=False),
        sa.Column("lineup_assumptions", postgresql.JSONB(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_run_id"],
            [f"{S}.model_run.id"],
            name=op.f("fk_game_prediction_model_run_id_model_run"),
        ),
        sa.ForeignKeyConstraint(
            ["game_id"], ["public.game.id"], name=op.f("fk_game_prediction_game_id_game")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_game_prediction")),
        sa.UniqueConstraint(
            "model_run_id", "game_id", name=op.f("uq_game_prediction_model_run_id")
        ),
        sa.CheckConstraint(
            " AND ".join(f"{c} >= 0 AND {c} <= 1" for c in PROB_COLS)
            + " AND abs("
            + " + ".join(PROB_COLS)
            + " - 1) < 1e-6",
            name=op.f("ck_game_prediction_probabilities_sum_to_one"),
        ),
        schema=S,
    )
    op.create_index(
        "ix_game_prediction_game_id_made_at", "game_prediction", ["game_id", "made_at"], schema=S
    )

    op.execute(
        f"""
        CREATE FUNCTION {S}.game_prediction_before_insert() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            g_start timestamptz;
            g_status text;
        BEGIN
            -- The database clock, never a value supplied by the client.
            NEW.made_at := clock_timestamp();
            SELECT start_utc, status INTO g_start, g_status FROM public.game WHERE id = NEW.game_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'game % does not exist', NEW.game_id USING ERRCODE = 'foreign_key_violation';
            END IF;
            IF NEW.made_at >= g_start OR g_status <> 'scheduled' THEN
                RAISE EXCEPTION 'prediction refused: game % has started (start %, status %)',
                    NEW.game_id, g_start, g_status USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {S}.refuse_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '%.% is append-only (% refused)', TG_TABLE_SCHEMA, TG_TABLE_NAME, TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {S}.refuse_truncate_with_rows() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            has_rows boolean;
        BEGIN
            EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I.%I)', TG_TABLE_SCHEMA, TG_TABLE_NAME) INTO has_rows;
            IF has_rows THEN
                RAISE EXCEPTION '%.% is append-only (TRUNCATE refused while it holds rows)', TG_TABLE_SCHEMA, TG_TABLE_NAME
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION {S}.model_run_before_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- Publishing, unpublishing and adding a note are the only allowed changes.
            IF (to_jsonb(NEW) - 'published' - 'notes') IS DISTINCT FROM (to_jsonb(OLD) - 'published' - 'notes') THEN
                RAISE EXCEPTION 'analytics.model_run: only published and notes may change'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        f"CREATE TRIGGER game_prediction_before_insert BEFORE INSERT ON {S}.game_prediction FOR EACH ROW EXECUTE FUNCTION {S}.game_prediction_before_insert()"
    )
    for table in ("game_prediction", "team_rating"):
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {S}.{table} FOR EACH ROW EXECUTE FUNCTION {S}.refuse_change()"
        )
    op.execute(
        f"CREATE TRIGGER model_run_no_delete BEFORE DELETE ON {S}.model_run FOR EACH ROW EXECUTE FUNCTION {S}.refuse_change()"
    )
    op.execute(
        f"CREATE TRIGGER model_run_before_update BEFORE UPDATE ON {S}.model_run FOR EACH ROW EXECUTE FUNCTION {S}.model_run_before_update()"
    )
    for table in ("game_prediction", "team_rating", "model_run"):
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {S}.{table} FOR EACH STATEMENT EXECUTE FUNCTION {S}.refuse_truncate_with_rows()"
        )


def downgrade() -> None:
    # Dropping the tables drops their triggers. This destroys stored predictions: dev only.
    op.drop_index("ix_game_prediction_game_id_made_at", table_name="game_prediction", schema=S)
    op.drop_table("game_prediction", schema=S)
    op.drop_table("team_rating", schema=S)
    op.drop_table("model_run", schema=S)
    for fn in (
        "game_prediction_before_insert",
        "refuse_change",
        "refuse_truncate_with_rows",
        "model_run_before_update",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {S}.{fn}()")
    op.execute(f"DROP SCHEMA IF EXISTS {S}")
