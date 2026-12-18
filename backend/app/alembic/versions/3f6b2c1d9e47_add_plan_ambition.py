"""Add the athlete's ambition to training plans

Revision ID: 3f6b2c1d9e47
Revises: 710cd27d759f
Create Date: 2026-12-18 12:00:00.000000

"""
import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

# revision identifiers, used by Alembic.
revision = '3f6b2c1d9e47'
down_revision = '710cd27d759f'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'training_plan',
        sa.Column(
            'ambition',
            sqlmodel.sql.sqltypes.AutoString(length=16),
            nullable=False,
            server_default='balanced',
        ),
    )


def downgrade():
    op.drop_column('training_plan', 'ambition')
