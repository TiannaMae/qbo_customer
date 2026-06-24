"""create qbo_tokens table

Revision ID: 345df4cabeae
Revises: 
Create Date: 2026-06-10 11:26:22.066956

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '345df4cabeae'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "qbo_tokens",
        sa.Column("realm_id", sa.Text, primary_key=True),
        sa.Column("access_token", sa.LargeBinary, nullable=False),
        sa.Column("refresh_token", sa.LargeBinary, nullable=False),
        sa.Column(
            "access_token_exp", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column(
            "refresh_token_exp", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column("company_name", sa.Text, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_table("qbo_tokens")
