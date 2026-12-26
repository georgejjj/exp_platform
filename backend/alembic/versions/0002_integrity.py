"""One attempt per participant. Refuse to discard or guess between legacy rows."""
from alembic import op
import sqlalchemy as sa

revision = "0002_integrity"
down_revision = "0001_baseline"

INDEXES = [
    ("ix_participants_group", "participants", ["experiment_id", "group"], False),
    ("ix_participants_created", "participants", ["experiment_id", "created_at", "id"], False),
    ("uq_prices_period", "price_sequences", ["experiment_id", "round_num", "stock_symbol", "period"], True),
    ("uq_sessions_round", "trading_sessions", ["participant_id", "round_num"], True),
    ("uq_trade_period", "trade_actions", ["trading_session_id", "period"], True),
    ("uq_snapshot_period", "portfolio_snapshots", ["trading_session_id", "period"], True),
    ("uq_questionnaire_phase", "questionnaires", ["experiment_id", "phase"], True),
    ("uq_response_question", "questionnaire_responses", ["participant_id", "questionnaire_id", "question_id"], True),
    ("uq_game_participant", "race_car_game_sessions", ["participant_id"], True),
    ("uq_game_round", "race_car_rounds", ["game_session_id", "round_number"], True),
    ("uq_guidance_period", "guidance_responses", ["trading_session_id", "period"], True),
    ("ix_events_created", "event_log", ["participant_id", "created_at"], False),
]


def upgrade():
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    pending = []
    for name, table, keys, unique in INDEXES:
        found = {i["name"]: i for i in inspector.get_indexes(table)}
        if name in found:
            if found[name]["column_names"] != keys or bool(found[name]["unique"]) != unique:
                raise RuntimeError(f"Conflicting index {name}")
            continue
        if unique:
            rows = sa.table(table, *(sa.column(key) for key in keys))
            duplicates = sa.select(sa.literal(1)).select_from(rows).group_by(
                *(rows.c[key] for key in keys)
            ).having(sa.func.count() > 1).limit(1)
            if conn.scalar(duplicates):
                raise RuntimeError(f"Duplicate records in {table} on {keys}. Back up and review before upgrading.")
        pending.append((name, table, keys, unique))
    for name, table, keys, unique in pending:
        op.create_index(name, table, keys, unique=unique)


def downgrade():
    for name, table, _, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
