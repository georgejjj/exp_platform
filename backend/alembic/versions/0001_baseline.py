"""Baseline schema, including databases previously initialized by app.seed."""
from alembic import op
import sqlalchemy as sa

revision = "0001_baseline"
down_revision = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())

    def _create_table(name, *fields):
        if name in existing:
            expected = {col.name for col in fields if isinstance(col, sa.Column)}
            found = {col["name"] for col in inspector.get_columns(name)}
            if expected - found:
                raise RuntimeError(f"Missing legacy columns in {name}: {expected - found}")
        else:
            op.create_table(name, *fields)

    def _create_index(name, table, *args, **kwargs):
        if table not in existing or name not in {i["name"] for i in inspector.get_indexes(table)}:
            op.create_index(name, table, *args, **kwargs)

    _create_table('experiments',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('config', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_experiments_code'), 'experiments', ['code'], unique=True)
    _create_table('researchers',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('username', sa.String(length=100), nullable=False),
        sa.Column('hashed_password', sa.String(length=500), nullable=False),
        sa.Column('display_name', sa.String(length=100), nullable=True),
        sa.Column('role', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_researchers_username'), 'researchers', ['username'], unique=True)
    _create_table('education_content',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('experiment_id', sa.String(36), nullable=False),
        sa.Column('bias_level', sa.String(length=20), nullable=False),
        sa.Column('version', sa.String(length=20), nullable=False),
        sa.Column('group_type', sa.String(length=30), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('participants',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('experiment_id', sa.String(36), nullable=False),
        sa.Column('session_token', sa.String(length=500), nullable=False),
        sa.Column('group', sa.String(length=30), nullable=True),
        sa.Column('current_step', sa.String(length=50), nullable=False),
        sa.Column('gender', sa.String(length=10), nullable=True),
        sa.Column('age_range', sa.String(length=20), nullable=True),
        sa.Column('education_level', sa.String(length=30), nullable=True),
        sa.Column('investment_experience', sa.String(length=30), nullable=True),
        sa.Column('risk_preference', sa.String(length=30), nullable=True),
        sa.Column('demographics_extra', sa.Text(), nullable=True),
        sa.Column('bias_level', sa.String(length=20), nullable=True),
        sa.Column('nickname', sa.String(length=50), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_participants_session_token'), 'participants', ['session_token'], unique=True)
    _create_table('price_sequences',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('experiment_id', sa.String(36), nullable=False),
        sa.Column('round_num', sa.Integer(), nullable=False),
        sa.Column('stock_symbol', sa.String(length=10), nullable=False),
        sa.Column('period', sa.Integer(), nullable=False),
        sa.Column('price', sa.Float(), nullable=False),
        sa.Column('direction', sa.String(length=10), nullable=True),
        sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('questionnaires',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('experiment_id', sa.String(36), nullable=False),
        sa.Column('phase', sa.String(length=30), nullable=False),
        sa.Column('questions', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('event_log',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('participant_id', sa.String(36), nullable=False),
        sa.Column('event_type', sa.String(length=50), nullable=False),
        sa.Column('page', sa.String(length=100), nullable=True),
        sa.Column('data', sa.Text(), nullable=True),
        sa.Column('client_timestamp', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['participant_id'], ['participants.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_index(op.f('ix_event_log_event_type'), 'event_log', ['event_type'], unique=False)
    _create_table('questionnaire_responses',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('participant_id', sa.String(36), nullable=False),
        sa.Column('questionnaire_id', sa.String(36), nullable=False),
        sa.Column('question_id', sa.String(length=50), nullable=False),
        sa.Column('phase', sa.String(length=30), nullable=False),
        sa.Column('selected_option', sa.String(length=10), nullable=False),
        sa.Column('is_correct', sa.Boolean(), nullable=True),
        sa.Column('response_time_ms', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['participant_id'], ['participants.id'], ),
        sa.ForeignKeyConstraint(['questionnaire_id'], ['questionnaires.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('race_car_game_sessions',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('participant_id', sa.String(36), nullable=False),
        sa.Column('total_intersections', sa.Integer(), nullable=False),
        sa.Column('current_index', sa.Integer(), nullable=False),
        sa.Column('coins', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('obstacle_sequence', sa.Text(), nullable=False),
        sa.Column('fallacy_score', sa.Float(), nullable=True),
        sa.Column('streak_reversal_ratio', sa.Float(), nullable=True),
        sa.Column('correct_count', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['participant_id'], ['participants.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('trading_sessions',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('participant_id', sa.String(36), nullable=False),
        sa.Column('round_num', sa.Integer(), nullable=False),
        sa.Column('current_period', sa.Integer(), nullable=False),
        sa.Column('total_periods', sa.Integer(), nullable=False),
        sa.Column('observation_periods', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('initial_cash', sa.Float(), nullable=False),
        sa.Column('final_cash', sa.Float(), nullable=True),
        sa.Column('final_portfolio_value', sa.Float(), nullable=True),
        sa.Column('pnl', sa.Float(), nullable=True),
        sa.Column('pnl_pct', sa.Float(), nullable=True),
        sa.Column('behavioral_fallacy_score', sa.Float(), nullable=True),
        sa.Column('streak_reversal_ratio', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['participant_id'], ['participants.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('guidance_responses',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('participant_id', sa.String(36), nullable=False),
        sa.Column('trading_session_id', sa.String(36), nullable=False),
        sa.Column('period', sa.Integer(), nullable=False),
        sa.Column('stock_symbol', sa.String(length=10), nullable=False),
        sa.Column('predicted_up_prob', sa.Float(), nullable=False),
        sa.Column('actual_up_prob', sa.Float(), nullable=False),
        sa.Column('shows_bias', sa.Boolean(), nullable=False),
        sa.Column('bias_type', sa.String(length=30), nullable=True),
        sa.Column('streak_length', sa.Integer(), nullable=True),
        sa.Column('streak_direction', sa.String(length=10), nullable=True),
        sa.Column('response_time_ms', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['participant_id'], ['participants.id'], ),
        sa.ForeignKeyConstraint(['trading_session_id'], ['trading_sessions.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('portfolio_snapshots',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('trading_session_id', sa.String(36), nullable=False),
        sa.Column('period', sa.Integer(), nullable=False),
        sa.Column('cash', sa.Float(), nullable=False),
        sa.Column('holdings', sa.Text(), nullable=False),
        sa.Column('total_value', sa.Float(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['trading_session_id'], ['trading_sessions.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('race_car_rounds',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('game_session_id', sa.String(36), nullable=False),
        sa.Column('round_number', sa.Integer(), nullable=False),
        sa.Column('prediction', sa.String(length=1), nullable=False),
        sa.Column('obstacle_side', sa.String(length=1), nullable=False),
        sa.Column('predicted_correctly', sa.Boolean(), nullable=False),
        sa.Column('jumped', sa.Boolean(), nullable=False),
        sa.Column('coins_earned', sa.Integer(), nullable=False),
        sa.Column('streak_length', sa.Integer(), nullable=False),
        sa.Column('streak_direction', sa.String(length=1), nullable=True),
        sa.Column('is_streak_reversal_prediction', sa.Boolean(), nullable=True),
        sa.Column('response_time_ms', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['game_session_id'], ['race_car_game_sessions.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    _create_table('trade_actions',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('trading_session_id', sa.String(36), nullable=False),
        sa.Column('period', sa.Integer(), nullable=False),
        sa.Column('stock_symbol', sa.String(length=10), nullable=False),
        sa.Column('action', sa.String(length=10), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('price', sa.Float(), nullable=False),
        sa.Column('total_amount', sa.Float(), nullable=False),
        sa.Column('streak_length', sa.Integer(), nullable=True),
        sa.Column('streak_direction', sa.String(length=10), nullable=True),
        sa.Column('is_streak_reversal_bet', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['trading_session_id'], ['trading_sessions.id'], ),
        sa.PrimaryKeyConstraint('id')
    )


def downgrade():
    raise RuntimeError("Restore a backup to remove the baseline. It may contain existing research data.")
