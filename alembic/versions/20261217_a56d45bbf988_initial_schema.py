"""initial schema

Revision ID: a56d45bbf988
Revises: 
Create Date: 2026-12-17 18:03:48.752817

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a56d45bbf988'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('customers',
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('hashed_password', sa.String(length=255), nullable=False),
    sa.Column('full_name', sa.String(length=200), nullable=False),
    sa.Column('company_name', sa.String(length=200), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_customers'))
    )
    op.create_index(op.f('ix_customers_email'), 'customers', ['email'], unique=True)
    op.create_table('analysis_requests',
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('company_name', sa.String(length=200), nullable=False),
    sa.Column('company_website', sa.String(length=2048), nullable=True),
    sa.Column('company_description', sa.Text(), nullable=True),
    sa.Column('competitor_1_name', sa.String(length=200), nullable=False),
    sa.Column('competitor_1_website', sa.String(length=2048), nullable=False),
    sa.Column('competitor_2_name', sa.String(length=200), nullable=False),
    sa.Column('competitor_2_website', sa.String(length=2048), nullable=False),
    sa.Column('priorities', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('recipient_email', sa.String(length=320), nullable=False),
    sa.Column('status', sa.Enum('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', name='analysis_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_message', sa.String(length=1000), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_analysis_requests_customer_id_customers'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analysis_requests'))
    )
    op.create_index('ix_analysis_requests_customer_created', 'analysis_requests', ['customer_id', 'created_at'], unique=False)
    op.create_index('ix_analysis_requests_customer_status', 'analysis_requests', ['customer_id', 'status'], unique=False)
    op.create_table('email_connections',
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('provider', sa.Enum('GMAIL', name='email_provider', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('sender_email', sa.String(length=320), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'ACTIVE', 'REVOKED', 'ERROR', name='email_connection_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('encrypted_credentials', sa.Text(), nullable=True),
    sa.Column('scopes', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('token_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_email_connections_customer_id_customers'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_email_connections')),
    sa.UniqueConstraint('customer_id', 'provider', name='uq_email_connections_customer_provider')
    )
    op.create_index('ix_email_connections_customer_status', 'email_connections', ['customer_id', 'status'], unique=False)
    op.create_table('analysis_reports',
    sa.Column('analysis_id', sa.Uuid(), nullable=False),
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('structured_data', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('markdown_content', sa.Text(), nullable=False),
    sa.Column('html_content', sa.Text(), nullable=True),
    sa.Column('sources', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('llm_provider', sa.String(length=64), nullable=True),
    sa.Column('llm_model', sa.String(length=128), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['analysis_id'], ['analysis_requests.id'], name=op.f('fk_analysis_reports_analysis_id_analysis_requests'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_analysis_reports_customer_id_customers'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analysis_reports')),
    sa.UniqueConstraint('analysis_id', name=op.f('uq_analysis_reports_analysis_id'))
    )
    op.create_index(op.f('ix_analysis_reports_customer_id'), 'analysis_reports', ['customer_id'], unique=False)
    op.create_table('email_deliveries',
    sa.Column('analysis_id', sa.Uuid(), nullable=False),
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('email_connection_id', sa.Uuid(), nullable=True),
    sa.Column('sender_email', sa.String(length=320), nullable=True),
    sa.Column('recipient_email', sa.String(length=320), nullable=False),
    sa.Column('subject', sa.String(length=300), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'SENDING', 'SENT', 'FAILED', name='email_delivery_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('provider_message_id', sa.String(length=256), nullable=True),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_message', sa.String(length=1000), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['analysis_id'], ['analysis_requests.id'], name=op.f('fk_email_deliveries_analysis_id_analysis_requests'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_email_deliveries_customer_id_customers'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['email_connection_id'], ['email_connections.id'], name=op.f('fk_email_deliveries_email_connection_id_email_connections'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_email_deliveries'))
    )
    op.create_index('ix_email_deliveries_analysis_created', 'email_deliveries', ['analysis_id', 'created_at'], unique=False)
    op.create_index('ix_email_deliveries_customer_status', 'email_deliveries', ['customer_id', 'status'], unique=False)
    op.create_index(op.f('ix_email_deliveries_email_connection_id'), 'email_deliveries', ['email_connection_id'], unique=False)
    op.create_table('workflow_executions',
    sa.Column('analysis_id', sa.Uuid(), nullable=False),
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('workflow_name', sa.String(length=128), nullable=False),
    sa.Column('external_execution_id', sa.String(length=128), nullable=True),
    sa.Column('attempt', sa.Integer(), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'TRIGGERED', 'RUNNING', 'SUCCEEDED', 'FAILED', name='workflow_execution_status', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('callback_token_hash', sa.String(length=128), nullable=True),
    sa.Column('triggered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_message', sa.String(length=1000), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['analysis_id'], ['analysis_requests.id'], name=op.f('fk_workflow_executions_analysis_id_analysis_requests'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_workflow_executions_customer_id_customers'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workflow_executions'))
    )
    op.create_index('ix_workflow_executions_analysis_created', 'workflow_executions', ['analysis_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_workflow_executions_customer_id'), 'workflow_executions', ['customer_id'], unique=False)
    op.create_index(op.f('ix_workflow_executions_external_execution_id'), 'workflow_executions', ['external_execution_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_workflow_executions_external_execution_id'), table_name='workflow_executions')
    op.drop_index(op.f('ix_workflow_executions_customer_id'), table_name='workflow_executions')
    op.drop_index('ix_workflow_executions_analysis_created', table_name='workflow_executions')
    op.drop_table('workflow_executions')
    op.drop_index(op.f('ix_email_deliveries_email_connection_id'), table_name='email_deliveries')
    op.drop_index('ix_email_deliveries_customer_status', table_name='email_deliveries')
    op.drop_index('ix_email_deliveries_analysis_created', table_name='email_deliveries')
    op.drop_table('email_deliveries')
    op.drop_index(op.f('ix_analysis_reports_customer_id'), table_name='analysis_reports')
    op.drop_table('analysis_reports')
    op.drop_index('ix_email_connections_customer_status', table_name='email_connections')
    op.drop_table('email_connections')
    op.drop_index('ix_analysis_requests_customer_status', table_name='analysis_requests')
    op.drop_index('ix_analysis_requests_customer_created', table_name='analysis_requests')
    op.drop_table('analysis_requests')
    op.drop_index(op.f('ix_customers_email'), table_name='customers')
    op.drop_table('customers')
