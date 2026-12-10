"""competition: every season, team, player and game belongs to one league

Additive only. Existing rows are all PWHL: they keep their ids, get competition_id = 1 and
their own id as source_id. Rows for other competitions take ids from league_entity_id_seq
(starting at 10,000,000). Three new tables hold what a competition without typed stats tables
needs: scores by set or quarter, and box score lines as JSON.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-10 18:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

TAGGED = ("season", "pro_team", "player", "game")


def upgrade() -> None:
    op.create_table(
        "competition",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("slug", sa.String(length=30), nullable=False),
        sa.Column("sport", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "timezone", sa.String(length=50), nullable=False, server_default="America/New_York"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.execute(
        "INSERT INTO competition (id, slug, sport, name) VALUES (1, 'pwhl', 'hockey', 'PWHL')"
    )
    op.execute("SELECT setval(pg_get_serial_sequence('competition', 'id'), 1)")
    op.execute("CREATE SEQUENCE league_entity_id_seq START WITH 10000000")

    for table in TAGGED:
        # A constant default: Postgres fills existing rows without rewriting the table.
        op.add_column(
            table,
            sa.Column("competition_id", sa.Integer(), nullable=False, server_default="1"),
        )
        op.add_column(table, sa.Column("source_id", sa.String(length=80), nullable=True))
        op.execute(f"UPDATE {table} SET source_id = id::text")
        op.create_foreign_key(
            f"fk_{table}_competition", table, "competition", ["competition_id"], ["id"]
        )
        op.create_unique_constraint(
            f"uq_{table}_competition_source", table, ["competition_id", "source_id"]
        )
    op.create_index("ix_pro_team_competition_code", "pro_team", ["competition_id", "code"])
    op.create_index("ix_game_competition_start", "game", ["competition_id", "start_utc"])

    op.create_table(
        "game_segment",
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("home_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("away_points", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("game_id", "number"),
    )
    op.create_table(
        "player_game_line",
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("pro_team_id", sa.Integer(), nullable=False),
        sa.Column("stats", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["player_id"], ["player.id"]),
        sa.ForeignKeyConstraint(["pro_team_id"], ["pro_team.id"]),
        sa.PrimaryKeyConstraint("game_id", "player_id"),
    )
    op.create_index("ix_player_game_line_player_id", "player_game_line", ["player_id"])
    op.create_table(
        "team_game_line",
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("pro_team_id", sa.Integer(), nullable=False),
        sa.Column("stats", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.ForeignKeyConstraint(["game_id"], ["game.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pro_team_id"], ["pro_team.id"]),
        sa.PrimaryKeyConstraint("game_id", "pro_team_id"),
    )


def downgrade() -> None:
    """Back to one league. Refuses if another competition has rows, so nothing is lost quietly."""
    conn = op.get_bind()
    for table in TAGGED:
        others = conn.execute(
            sa.text(f"SELECT count(*) FROM {table} WHERE competition_id <> 1")
        ).scalar()
        if others:
            raise RuntimeError(
                f"{table} has {others} rows from other competitions; remove them before downgrading"
            )
    op.drop_table("team_game_line")
    op.drop_index("ix_player_game_line_player_id", table_name="player_game_line")
    op.drop_table("player_game_line")
    op.drop_table("game_segment")
    op.drop_index("ix_game_competition_start", table_name="game")
    op.drop_index("ix_pro_team_competition_code", table_name="pro_team")
    for table in TAGGED:
        op.drop_constraint(f"uq_{table}_competition_source", table, type_="unique")
        op.drop_constraint(f"fk_{table}_competition", table, type_="foreignkey")
        op.drop_column(table, "source_id")
        op.drop_column(table, "competition_id")
    op.execute("DROP SEQUENCE league_entity_id_seq")
    op.drop_table("competition")
