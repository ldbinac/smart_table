"""
为 operation_logs 增加操作审计字段

- entity_key: 记录非 UUID 实体标识（插件 ID、第三方应用 ID、配置键等）
- status: 记录操作结果（success / failure）

Revision ID: 20261130_0001
Revises: 20261029_0001
Create Date: 2026-11-30 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '20261130_0001'
down_revision = '20261029_0001'
branch_labels = None
depends_on = None

_TABLE = 'operation_logs'


def _column_names(conn):
    return {c['name'] for c in sa.inspect(conn).get_columns(_TABLE)}


def upgrade():
    conn = op.get_bind()
    existing = _column_names(conn)

    if 'entity_key' not in existing:
        op.add_column(_TABLE, sa.Column('entity_key', sa.String(100), nullable=True))
        op.create_index('ix_op_log_entity_key', _TABLE, ['entity_key'])
    if 'status' not in existing:
        op.add_column(
            _TABLE,
            sa.Column('status', sa.String(20), nullable=False, server_default='success')
        )
        op.execute("UPDATE operation_logs SET status = 'success' WHERE status IS NULL")


def downgrade():
    conn = op.get_bind()
    existing = _column_names(conn)

    if 'status' in existing:
        op.drop_column(_TABLE, 'status')
    if 'entity_key' in existing:
        try:
            op.drop_index('ix_op_log_entity_key', table_name=_TABLE)
        except Exception:
            pass
        op.drop_column(_TABLE, 'entity_key')
