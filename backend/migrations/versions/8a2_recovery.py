"""Add durable AI dispatch receipts and immutable reconciliation decisions.

Additive only: the Phase 8A.1 eight-table baseline is unchanged.
"""
from alembic import op
import sqlalchemy as sa

revision = '8a2_recovery'
down_revision = '8a1_initial'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('ai_job_executions',
    sa.Column('job_id', sa.String(length=36), nullable=False),
    sa.Column('reservation_id', sa.String(length=36), nullable=False),
    sa.Column('phase', sa.String(length=30), nullable=False),
    sa.Column('claim_token', sa.String(length=36), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('dispatched_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('measured_credits', sa.BigInteger(), nullable=True),
    sa.Column('usage_json', sa.JSON(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("phase IN ('reserved','running','measured','completed','known_failed','needs_reconciliation','resolved')", name='ck_ai_execution_phase'),
    sa.CheckConstraint('measured_credits IS NULL OR measured_credits >= 0', name='ck_ai_measurement_nonnegative'),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], ),
    sa.ForeignKeyConstraint(['reservation_id'], ['credit_reservations.id'], ),
    sa.PrimaryKeyConstraint('job_id'),
    sa.UniqueConstraint('reservation_id')
    )
    op.create_index(op.f('ix_ai_job_executions_lease_expires_at'), 'ai_job_executions', ['lease_expires_at'], unique=False)
    op.create_index(op.f('ix_ai_job_executions_phase'), 'ai_job_executions', ['phase'], unique=False)
    op.create_table('ai_job_resolutions',
    sa.Column('job_id', sa.String(length=36), nullable=False),
    sa.Column('reference', sa.String(length=160), nullable=False),
    sa.Column('decision', sa.String(length=20), nullable=False),
    sa.Column('charged_credits', sa.Integer(), nullable=False),
    sa.Column('calculated_credits', sa.BigInteger(), nullable=True),
    sa.Column('waived_credits', sa.BigInteger(), nullable=True),
    sa.Column('cap_to_reservation', sa.Boolean(), nullable=False),
    sa.Column('reason', sa.String(length=1000), nullable=False),
    sa.Column('evidence_reference', sa.String(length=200), nullable=False),
    sa.Column('evidence_kind', sa.String(length=40), nullable=False),
    sa.Column('usage_basis', sa.String(length=1000), nullable=False),
    sa.Column('usage_json', sa.JSON(), nullable=True),
    sa.Column('actor', sa.String(length=200), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("charged_credits >= 0 AND (decision = 'settle' OR charged_credits = 0)", name='ck_ai_resolution_amount'),
    sa.CheckConstraint("decision IN ('settle','release','waive_uncertain')", name='ck_ai_resolution_decision'),
    sa.CheckConstraint("(decision = 'waive_uncertain' AND calculated_credits IS NULL AND waived_credits IS NULL) OR (decision != 'waive_uncertain' AND calculated_credits IS NOT NULL AND waived_credits IS NOT NULL AND calculated_credits >= charged_credits AND waived_credits = calculated_credits - charged_credits)", name='ck_ai_resolution_cap'),
    sa.ForeignKeyConstraint(['job_id'], ['ai_job_executions.job_id'], ),
    sa.PrimaryKeyConstraint('job_id'),
    sa.UniqueConstraint('reference')
    )
    if op.get_context().dialect.name == 'sqlite':
        for action in ('UPDATE', 'DELETE'):
            op.execute(f'CREATE TRIGGER uc_ai_resolution_no_{action.lower()} BEFORE {action} ON ai_job_resolutions '
                       "BEGIN SELECT RAISE(ABORT, 'AI reconciliation decisions are immutable'); END")
    elif op.get_context().dialect.name == 'postgresql':
        op.execute("""CREATE FUNCTION uc_ai_resolution_immutable() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'AI reconciliation decisions are immutable'; END $$""")
        op.execute('CREATE TRIGGER uc_ai_resolution_no_mutation BEFORE UPDATE OR DELETE '
                   'ON ai_job_resolutions FOR EACH ROW EXECUTE FUNCTION uc_ai_resolution_immutable()')


def downgrade():
    if not op.get_context().as_sql:
        if op.get_bind().execute(sa.text('SELECT 1 FROM ai_job_executions LIMIT 1')).first():
            raise RuntimeError('Refusing recovery downgrade on a nonempty execution history')
    op.drop_table('ai_job_resolutions')
    if op.get_context().dialect.name == 'postgresql':
        op.execute('DROP FUNCTION uc_ai_resolution_immutable()')
    op.drop_index(op.f('ix_ai_job_executions_phase'), table_name='ai_job_executions')
    op.drop_index(op.f('ix_ai_job_executions_lease_expires_at'), table_name='ai_job_executions')
    op.drop_table('ai_job_executions')
