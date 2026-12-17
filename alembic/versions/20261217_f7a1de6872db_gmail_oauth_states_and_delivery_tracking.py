"""gmail oauth states and delivery tracking

Revision ID: f7a1de6872db
Revises: 6bedc49c089f
Create Date: 2026-12-17 19:38:56.576252

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f7a1de6872db'
down_revision: str | None = '6bedc49c089f'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('oauth_states',
    sa.Column('customer_id', sa.Uuid(), nullable=False),
    sa.Column('provider', sa.Enum('GMAIL', name='oauth_state_provider', native_enum=False, create_constraint=True, length=32), nullable=False),
    sa.Column('state_hash', sa.String(length=64), nullable=False),
    sa.Column('code_verifier_encrypted', sa.Text(), nullable=False),
    sa.Column('login_hint', sa.String(length=320), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_oauth_states_customer_id_customers'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_oauth_states')),
    sa.UniqueConstraint('state_hash', name=op.f('uq_oauth_states_state_hash'))
    )
    op.create_index(op.f('ix_oauth_states_customer_id'), 'oauth_states', ['customer_id'], unique=False)
    op.add_column('email_connections', sa.Column('provider_account_id', sa.String(length=255), nullable=True))
    op.add_column('email_connections', sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('email_connections', sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('email_connections', sa.Column('last_error_code', sa.String(length=64), nullable=True))
    op.create_index('uq_email_connections_active_sender', 'email_connections', ['provider', 'sender_email'], unique=True, postgresql_where=sa.text("status = 'ACTIVE'"), sqlite_where=sa.text("status = 'ACTIVE'"))
    op.add_column('email_deliveries', sa.Column('provider', sa.String(length=32), server_default='GMAIL', nullable=False))
    op.alter_column('email_deliveries', 'provider', server_default=None)
    op.add_column('email_deliveries', sa.Column('sending_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('email_deliveries', sa.Column('failed_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('email_deliveries', 'failed_at')
    op.drop_column('email_deliveries', 'sending_started_at')
    op.drop_column('email_deliveries', 'provider')
    op.drop_index('uq_email_connections_active_sender', table_name='email_connections', postgresql_where=sa.text("status = 'ACTIVE'"), sqlite_where=sa.text("status = 'ACTIVE'"))
    op.drop_column('email_connections', 'last_error_code')
    op.drop_column('email_connections', 'last_used_at')
    op.drop_column('email_connections', 'revoked_at')
    op.drop_column('email_connections', 'provider_account_id')
    op.drop_index(op.f('ix_oauth_states_customer_id'), table_name='oauth_states')
    op.drop_table('oauth_states')
