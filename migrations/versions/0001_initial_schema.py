"""initial schema

Revision ID: 0001
Revises: 
Create Date: 2026-12-21 10:43:48.808012
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('inboxes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('widget_key', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('website_url', sa.String(length=300), nullable=False),
    sa.Column('allowed_origins', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('greeting', sa.String(length=500), nullable=False),
    sa.Column('theme_color', sa.String(length=7), nullable=False),
    sa.Column('auto_assign', sa.Boolean(), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('prechat_enabled', sa.Boolean(), nullable=False),
    sa.Column('form', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('last_assigned', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('widget_key')
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=200), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('role', sa.String(length=10), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('all_inboxes', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='offline', nullable=False),
    sa.Column('max_open', sa.Integer(), server_default='5', nullable=False),
    sa.Column('token_version', sa.Integer(), server_default='0', nullable=False),
    sa.CheckConstraint("role IN ('admin', 'agent')", name='users_role'),
    sa.CheckConstraint("status IN ('online', 'busy', 'offline')", name='users_status'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('conversations',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('inbox_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='open', nullable=False),
    sa.Column('assignee_id', sa.Integer(), nullable=True),
    sa.Column('last_replier', sa.Integer(), nullable=True),
    sa.Column('answers', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('visitor_page', sa.String(length=500), server_default='', nullable=False),
    sa.Column('visitor_browser', sa.String(length=300), server_default='', nullable=False),
    sa.Column('visitor_ip', sa.String(length=64), server_default='', nullable=False),
    sa.Column('last_seq', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('open', 'pending', 'resolved')", name='conversations_status'),
    sa.ForeignKeyConstraint(['assignee_id'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['inbox_id'], ['inboxes.id'], ),
    sa.ForeignKeyConstraint(['last_replier'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('chats_by_assignee', 'conversations', ['assignee_id', 'status'], unique=False)
    op.create_index('chats_by_inbox', 'conversations', ['inbox_id', 'created_at'], unique=False)
    op.create_index('chats_waiting', 'conversations', ['created_at'], unique=False, postgresql_where=sa.text("assignee_id IS NULL AND status <> 'resolved'"))
    op.create_table('inbox_agents',
    sa.Column('inbox_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['inbox_id'], ['inboxes.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('inbox_id', 'user_id')
    )
    op.create_index(op.f('ix_inbox_agents_user_id'), 'inbox_agents', ['user_id'], unique=False)
    op.create_table('events',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('conversation_id', sa.UUID(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('events_by_chat', 'events', ['conversation_id', 'id'], unique=False)
    op.create_table('messages',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('conversation_id', sa.UUID(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('client_msg_id', sa.UUID(), nullable=False),
    sa.Column('sender', sa.String(length=10), nullable=False),
    sa.Column('sender_name', sa.String(length=100), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("sender IN ('visitor', 'staff')", name='messages_sender'),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('conversation_id', 'client_msg_id', name='messages_client_id'),
    sa.UniqueConstraint('conversation_id', 'seq', name='messages_seq')
    )
    op.create_table('reads',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('conversation_id', sa.UUID(), nullable=False),
    sa.Column('last_read_seq', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'conversation_id')
    )
    op.create_table('transcript_jobs',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('conversation_id', sa.UUID(), nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('to_email', sa.String(length=200), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='pending', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('next_try', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name='transcript_jobs_status'),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('event_id')
    )
    op.create_index('jobs_due', 'transcript_jobs', ['status', 'next_try'], unique=False)


def downgrade():
    op.drop_index('jobs_due', table_name='transcript_jobs')
    op.drop_table('transcript_jobs')
    op.drop_table('reads')
    op.drop_table('messages')
    op.drop_index('events_by_chat', table_name='events')
    op.drop_table('events')
    op.drop_index(op.f('ix_inbox_agents_user_id'), table_name='inbox_agents')
    op.drop_table('inbox_agents')
    op.drop_index('chats_waiting', table_name='conversations', postgresql_where=sa.text("assignee_id IS NULL AND status <> 'resolved'"))
    op.drop_index('chats_by_inbox', table_name='conversations')
    op.drop_index('chats_by_assignee', table_name='conversations')
    op.drop_table('conversations')
    op.drop_table('users')
    op.drop_table('inboxes')
