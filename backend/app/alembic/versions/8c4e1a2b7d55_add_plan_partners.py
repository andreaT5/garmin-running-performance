"""Running partners on training plans

Revision ID: 8c4e1a2b7d55
Revises: 3f6b2c1d9e47
Create Date: 2026-12-18 15:00:00.000000

"""
import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '8c4e1a2b7d55'
down_revision = '3f6b2c1d9e47'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('training_plan', sa.Column('partner_user_id', sa.Uuid(), nullable=True))
    op.add_column(
        'training_plan',
        sa.Column('partner_status', sqlmodel.sql.sqltypes.AutoString(length=16), nullable=True),
    )
    op.add_column('training_plan', sa.Column('partner_since', sa.Date(), nullable=True))
    op.add_column(
        'training_plan', sa.Column('partner_first_revision', sa.Integer(), nullable=True)
    )
    op.create_index(
        op.f('ix_training_plan_partner_user_id'), 'training_plan', ['partner_user_id'], unique=False
    )
    op.create_foreign_key(
        'training_plan_partner_user_id_fkey', 'training_plan', 'user',
        ['partner_user_id'], ['id'], ondelete='SET NULL',
    )
    op.add_column(
        'plan_revision',
        sa.Column('approvals', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        'plan_revision',
        sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column('plan_revision', sa.Column('pace_user_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(
        'plan_revision_pace_user_id_fkey', 'plan_revision', 'user',
        ['pace_user_id'], ['id'], ondelete='SET NULL',
    )


def downgrade():
    op.drop_constraint('plan_revision_pace_user_id_fkey', 'plan_revision', type_='foreignkey')
    op.drop_column('plan_revision', 'pace_user_id')
    op.drop_column('plan_revision', 'settings')
    op.drop_column('plan_revision', 'approvals')
    op.drop_constraint('training_plan_partner_user_id_fkey', 'training_plan', type_='foreignkey')
    op.drop_index(op.f('ix_training_plan_partner_user_id'), table_name='training_plan')
    op.drop_column('training_plan', 'partner_first_revision')
    op.drop_column('training_plan', 'partner_since')
    op.drop_column('training_plan', 'partner_status')
    op.drop_column('training_plan', 'partner_user_id')
