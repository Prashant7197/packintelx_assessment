"""workflow callbacks and report metadata

Revision ID: 6bedc49c089f
Revises: a56d45bbf988
Create Date: 2026-12-17 18:31:30.369358

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '6bedc49c089f'
down_revision: str | None = 'a56d45bbf988'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Server defaults backfill existing rows, then are removed (the ORM supplies values).
    op.add_column('analysis_reports', sa.Column('schema_version', sa.String(length=16), server_default='1.0', nullable=False))
    op.add_column('analysis_reports', sa.Column('report_metadata', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), server_default=sa.text("'{}'"), nullable=False))
    op.alter_column('analysis_reports', 'schema_version', server_default=None)
    op.alter_column('analysis_reports', 'report_metadata', server_default=None)
    op.add_column('workflow_executions', sa.Column('callback_received_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('workflow_executions', sa.Column('duplicate_callbacks', sa.Integer(), server_default='0', nullable=False))
    op.create_index('ix_workflow_executions_status_triggered', 'workflow_executions', ['status', 'triggered_at'], unique=False)
    op.drop_column('workflow_executions', 'callback_token_hash')


def downgrade() -> None:
    op.add_column('workflow_executions', sa.Column('callback_token_hash', sa.VARCHAR(length=128), autoincrement=False, nullable=True))
    op.drop_index('ix_workflow_executions_status_triggered', table_name='workflow_executions')
    op.drop_column('workflow_executions', 'duplicate_callbacks')
    op.drop_column('workflow_executions', 'callback_received_at')
    op.drop_column('analysis_reports', 'report_metadata')
    op.drop_column('analysis_reports', 'schema_version')
