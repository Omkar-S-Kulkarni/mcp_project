"""add profile preference_cleared_at

Revision ID: 4a8c91d2e3f0
Revises: 234b1035b2cb
Create Date: 2026-12-22 14:08:30.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4a8c91d2e3f0"
down_revision: str | Sequence[str] | None = "234b1035b2cb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("preference_cleared_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("profiles", "preference_cleared_at")
