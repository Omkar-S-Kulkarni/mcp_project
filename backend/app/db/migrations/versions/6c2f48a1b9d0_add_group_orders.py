"""add group orders and group order items

Revision ID: 6c2f48a1b9d0
Revises: 4a8c91d2e3f0
Create Date: 2026-12-22 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "6c2f48a1b9d0"
down_revision: str | Sequence[str] | None = "4a8c91d2e3f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
    op.create_table(
        "group_orders",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("host_user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("restaurant_id", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("order_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('OPEN', 'PLACED', 'REVOKED')", name="ck_group_orders_valid_group_status"
        ),
        sa.ForeignKeyConstraint(
            ["host_user_id"],
            ["users.id"],
            name="fk_group_orders_host_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_group_orders_order_id_orders", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name="fk_group_orders_restaurant_id_restaurants",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_group_orders"),
        sa.UniqueConstraint("token_hash", name="uq_group_orders_token_hash"),
    )
    op.create_index(
        "ix_group_orders_host_created", "group_orders", ["host_user_id", "created_at"], unique=False
    )
    op.create_index("ix_group_orders_host_user_id", "group_orders", ["host_user_id"], unique=False)
    op.create_index(
        "ix_group_orders_restaurant_id", "group_orders", ["restaurant_id"], unique=False
    )
    op.create_index("ix_group_orders_token_hash", "group_orders", ["token_hash"], unique=True)

    op.create_table(
        "group_order_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("group_order_id", sa.String(length=36), nullable=False),
        sa.Column("participant_name", sa.String(length=80), nullable=False),
        sa.Column("participant_role", sa.String(length=16), nullable=False),
        sa.Column("diet_checked", sa.String(length=20), nullable=False),
        sa.Column("allergens_checked", json_type, nullable=False),
        sa.Column("dish_id", sa.String(length=16), nullable=False),
        sa.Column("dish_name", sa.String(length=200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_paise", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "participant_role IN ('host', 'guest')",
            name="ck_group_order_items_valid_participant_role",
        ),
        sa.CheckConstraint("quantity > 0", name="ck_group_order_items_positive_group_quantity"),
        sa.CheckConstraint(
            "unit_price_paise > 0", name="ck_group_order_items_positive_group_unit_price"
        ),
        sa.ForeignKeyConstraint(
            ["dish_id"],
            ["dishes.id"],
            name="fk_group_order_items_dish_id_dishes",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_order_id"],
            ["group_orders.id"],
            name="fk_group_order_items_group_order_id_group_orders",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_group_order_items"),
    )
    op.create_index("ix_group_order_items_dish_id", "group_order_items", ["dish_id"], unique=False)
    op.create_index(
        "ix_group_order_items_group_order_id", "group_order_items", ["group_order_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_group_order_items_group_order_id", table_name="group_order_items")
    op.drop_index("ix_group_order_items_dish_id", table_name="group_order_items")
    op.drop_table("group_order_items")
    op.drop_index("ix_group_orders_token_hash", table_name="group_orders")
    op.drop_index("ix_group_orders_restaurant_id", table_name="group_orders")
    op.drop_index("ix_group_orders_host_user_id", table_name="group_orders")
    op.drop_index("ix_group_orders_host_created", table_name="group_orders")
    op.drop_table("group_orders")
