"""Frozen baseline of the eight Phase 3-5B tables for new empty databases.

Generated from current model metadata using a disposable in-memory SQLite database.
PostgreSQL DDL is separately compiled offline; this revision never imports live models.
"""
from alembic import op
import sqlalchemy as sa

revision = '8a1_initial'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('users',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('display_name', sa.String(length=200), nullable=True),
    sa.Column('email', sa.String(length=320), nullable=True),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_index(op.f('ix_users_role'), 'users', ['role'], unique=False)
    op.create_index(op.f('ix_users_status'), 'users', ['status'], unique=False)
    op.create_table('device_sessions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('device_label', sa.String(length=200), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_device_sessions_expires_at'), 'device_sessions', ['expires_at'], unique=False)
    op.create_index(op.f('ix_device_sessions_revoked_at'), 'device_sessions', ['revoked_at'], unique=False)
    op.create_index(op.f('ix_device_sessions_token_hash'), 'device_sessions', ['token_hash'], unique=True)
    op.create_index(op.f('ix_device_sessions_user_id'), 'device_sessions', ['user_id'], unique=False)
    op.create_table('invites',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.String(length=200), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_invites_code_hash'), 'invites', ['code_hash'], unique=True)
    op.create_index(op.f('ix_invites_expires_at'), 'invites', ['expires_at'], unique=False)
    op.create_index(op.f('ix_invites_user_id'), 'invites', ['user_id'], unique=False)
    op.create_table('jobs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('type', sa.String(length=50), nullable=False),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('result_json', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_jobs_status'), 'jobs', ['status'], unique=False)
    op.create_index(op.f('ix_jobs_type'), 'jobs', ['type'], unique=False)
    op.create_index(op.f('ix_jobs_user_id'), 'jobs', ['user_id'], unique=False)
    op.create_table('credit_reservations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('amount_reserved', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('idempotency_key', sa.String(length=200), nullable=False),
    sa.Column('request_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('related_job_id', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('settlement_key', sa.String(length=200), nullable=True),
    sa.Column('settlement_fingerprint', sa.String(length=64), nullable=True),
    sa.Column('amount_settled', sa.Integer(), nullable=True),
    sa.Column('settled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('release_key', sa.String(length=200), nullable=True),
    sa.Column('release_fingerprint', sa.String(length=64), nullable=True),
    sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint('amount_reserved > 0', name='ck_credit_reservation_positive'),
    sa.ForeignKeyConstraint(['related_job_id'], ['jobs.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'idempotency_key', name='uq_credit_reservation_user_key'),
    sa.UniqueConstraint('user_id', 'release_key', name='uq_credit_release_user_key'),
    sa.UniqueConstraint('user_id', 'settlement_key', name='uq_credit_settlement_user_key')
    )
    op.create_index(op.f('ix_credit_reservations_expires_at'), 'credit_reservations', ['expires_at'], unique=False)
    op.create_index(op.f('ix_credit_reservations_related_job_id'), 'credit_reservations', ['related_job_id'], unique=False)
    op.create_index(op.f('ix_credit_reservations_status'), 'credit_reservations', ['status'], unique=False)
    op.create_index(op.f('ix_credit_reservations_user_id'), 'credit_reservations', ['user_id'], unique=False)
    op.create_table('credit_ledger_entries',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('amount', sa.Integer(), nullable=False),
    sa.Column('entry_type', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('idempotency_key', sa.String(length=200), nullable=False),
    sa.Column('request_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('related_job_id', sa.String(length=36), nullable=True),
    sa.Column('reservation_id', sa.String(length=36), nullable=True),
    sa.Column('related_entry_id', sa.String(length=36), nullable=True),
    sa.Column('note', sa.String(length=1000), nullable=True),
    sa.Column('metadata_json', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=200), nullable=True),
    sa.CheckConstraint("status = 'posted'", name='ck_credit_ledger_posted'),
    sa.CheckConstraint('amount != 0', name='ck_credit_ledger_nonzero'),
    sa.ForeignKeyConstraint(['related_entry_id'], ['credit_ledger_entries.id'], ),
    sa.ForeignKeyConstraint(['related_job_id'], ['jobs.id'], ),
    sa.ForeignKeyConstraint(['reservation_id'], ['credit_reservations.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'idempotency_key', name='uq_credit_ledger_user_key')
    )
    op.create_index(op.f('ix_credit_ledger_entries_created_at'), 'credit_ledger_entries', ['created_at'], unique=False)
    op.create_index(op.f('ix_credit_ledger_entries_entry_type'), 'credit_ledger_entries', ['entry_type'], unique=False)
    op.create_index(op.f('ix_credit_ledger_entries_related_entry_id'), 'credit_ledger_entries', ['related_entry_id'], unique=False)
    op.create_index(op.f('ix_credit_ledger_entries_related_job_id'), 'credit_ledger_entries', ['related_job_id'], unique=False)
    op.create_index(op.f('ix_credit_ledger_entries_reservation_id'), 'credit_ledger_entries', ['reservation_id'], unique=False)
    op.create_index(op.f('ix_credit_ledger_entries_status'), 'credit_ledger_entries', ['status'], unique=False)
    op.create_index(op.f('ix_credit_ledger_entries_user_id'), 'credit_ledger_entries', ['user_id'], unique=False)
    op.create_table('reasoning_job_details',
    sa.Column('job_id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('idempotency_key', sa.String(length=160), nullable=False),
    sa.Column('request_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('task_type', sa.String(length=50), nullable=False),
    sa.Column('schema_version', sa.String(length=60), nullable=False),
    sa.Column('provider', sa.String(length=30), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('provider_model', sa.String(length=100), nullable=True),
    sa.Column('reservation_id', sa.String(length=36), nullable=False),
    sa.Column('provider_request_id', sa.String(length=200), nullable=True),
    sa.Column('usage_json', sa.JSON(), nullable=True),
    sa.Column('pricing_json', sa.JSON(), nullable=False),
    sa.Column('image_count', sa.Integer(), nullable=False),
    sa.Column('input_bytes', sa.Integer(), nullable=False),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('retry_count', sa.Integer(), nullable=False),
    sa.Column('failure_category', sa.String(length=60), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('result_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], ),
    sa.ForeignKeyConstraint(['reservation_id'], ['credit_reservations.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('job_id'),
    sa.UniqueConstraint('user_id', 'idempotency_key', name='uq_reasoning_user_key')
    )
    op.create_index(op.f('ix_reasoning_job_details_reservation_id'), 'reasoning_job_details', ['reservation_id'], unique=False)
    op.create_index(op.f('ix_reasoning_job_details_result_expires_at'), 'reasoning_job_details', ['result_expires_at'], unique=False)
    op.create_index(op.f('ix_reasoning_job_details_user_id'), 'reasoning_job_details', ['user_id'], unique=False)
    op.create_table('transcription_job_details',
    sa.Column('job_id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=36), nullable=False),
    sa.Column('idempotency_key', sa.String(length=200), nullable=False),
    sa.Column('request_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('input_sha256', sa.String(length=64), nullable=False),
    sa.Column('input_size', sa.Integer(), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('language', sa.String(length=20), nullable=True),
    sa.Column('prompt_sha256', sa.String(length=64), nullable=False),
    sa.Column('reservation_id', sa.String(length=36), nullable=False),
    sa.Column('provider_request_id', sa.String(length=200), nullable=True),
    sa.Column('usage_json', sa.JSON(), nullable=True),
    sa.Column('pricing_json', sa.JSON(), nullable=True),
    sa.Column('failure_category', sa.String(length=50), nullable=True),
    sa.Column('failure_message', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], ),
    sa.ForeignKeyConstraint(['reservation_id'], ['credit_reservations.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('job_id'),
    sa.UniqueConstraint('user_id', 'idempotency_key', name='uq_transcription_user_key')
    )
    op.create_index(op.f('ix_transcription_job_details_reservation_id'), 'transcription_job_details', ['reservation_id'], unique=False)
    op.create_index(op.f('ix_transcription_job_details_user_id'), 'transcription_job_details', ['user_id'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_transcription_job_details_user_id'), table_name='transcription_job_details')
    op.drop_index(op.f('ix_transcription_job_details_reservation_id'), table_name='transcription_job_details')
    op.drop_table('transcription_job_details')
    op.drop_index(op.f('ix_reasoning_job_details_user_id'), table_name='reasoning_job_details')
    op.drop_index(op.f('ix_reasoning_job_details_result_expires_at'), table_name='reasoning_job_details')
    op.drop_index(op.f('ix_reasoning_job_details_reservation_id'), table_name='reasoning_job_details')
    op.drop_table('reasoning_job_details')
    op.drop_index(op.f('ix_credit_ledger_entries_user_id'), table_name='credit_ledger_entries')
    op.drop_index(op.f('ix_credit_ledger_entries_status'), table_name='credit_ledger_entries')
    op.drop_index(op.f('ix_credit_ledger_entries_reservation_id'), table_name='credit_ledger_entries')
    op.drop_index(op.f('ix_credit_ledger_entries_related_job_id'), table_name='credit_ledger_entries')
    op.drop_index(op.f('ix_credit_ledger_entries_related_entry_id'), table_name='credit_ledger_entries')
    op.drop_index(op.f('ix_credit_ledger_entries_entry_type'), table_name='credit_ledger_entries')
    op.drop_index(op.f('ix_credit_ledger_entries_created_at'), table_name='credit_ledger_entries')
    op.drop_table('credit_ledger_entries')
    op.drop_index(op.f('ix_credit_reservations_user_id'), table_name='credit_reservations')
    op.drop_index(op.f('ix_credit_reservations_status'), table_name='credit_reservations')
    op.drop_index(op.f('ix_credit_reservations_related_job_id'), table_name='credit_reservations')
    op.drop_index(op.f('ix_credit_reservations_expires_at'), table_name='credit_reservations')
    op.drop_table('credit_reservations')
    op.drop_index(op.f('ix_jobs_user_id'), table_name='jobs')
    op.drop_index(op.f('ix_jobs_type'), table_name='jobs')
    op.drop_index(op.f('ix_jobs_status'), table_name='jobs')
    op.drop_table('jobs')
    op.drop_index(op.f('ix_invites_user_id'), table_name='invites')
    op.drop_index(op.f('ix_invites_expires_at'), table_name='invites')
    op.drop_index(op.f('ix_invites_code_hash'), table_name='invites')
    op.drop_table('invites')
    op.drop_index(op.f('ix_device_sessions_user_id'), table_name='device_sessions')
    op.drop_index(op.f('ix_device_sessions_token_hash'), table_name='device_sessions')
    op.drop_index(op.f('ix_device_sessions_revoked_at'), table_name='device_sessions')
    op.drop_index(op.f('ix_device_sessions_expires_at'), table_name='device_sessions')
    op.drop_table('device_sessions')
    op.drop_index(op.f('ix_users_status'), table_name='users')
    op.drop_index(op.f('ix_users_role'), table_name='users')
    op.drop_table('users')
