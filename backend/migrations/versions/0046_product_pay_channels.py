"""Payment methods per product (issue #132 §1, ADR-063): ``products.pay_channels``.

``NULL`` (every existing row) = every payment channel the shop has switched on, exactly as
before. A list narrows the product to those channels; the API checks the ids, the database only
refuses an empty list (an empty list would make the product unpayable).

Revision ID: 0046_product_pay_channels
Revises: 0045_delivery_format_i18n
"""

from __future__ import annotations

from alembic import op

revision = "0046_product_pay_channels"
down_revision = "0045_delivery_format_i18n"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE products ADD COLUMN pay_channels text[]")
    op.execute(
        "ALTER TABLE products ADD CONSTRAINT ck_products_pay_channels_not_empty "
        "CHECK (pay_channels IS NULL OR cardinality(pay_channels) BETWEEN 1 AND 32)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS ck_products_pay_channels_not_empty")
    op.execute("ALTER TABLE products DROP COLUMN IF EXISTS pay_channels")
