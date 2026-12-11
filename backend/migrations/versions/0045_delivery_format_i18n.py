"""Delivery labels per language (issue #131 §4, ADR-061): ``products.delivery_format_i18n``.

``delivery_format`` stays as it is (the fallback every reader understands); the new map holds the
labels per locale (``en`` / ``zh-CN``), joined with the product's ``delivery_separator`` exactly
like ``delivery_format``. The system's own English defaults get their Chinese labels at once;
labels staff typed are left alone (nothing is machine-translated).

Revision ID: 0045_delivery_format_i18n
Revises: 0044_sms_sessions
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0045_delivery_format_i18n"
down_revision = "0044_sms_sessions"
branch_labels = None
depends_on = None

# (default English labels the API itself writes, the same labels in Chinese)
DEFAULTS = (
    ("Card code", "卡密"),
    (
        "Plan----Account----Supplier order",
        "套餐----账号----供应商订单",
    ),
    (
        "Card number----Expiry (MM/YY)----CVV",
        "卡号----有效期 (MM/YY)----CVV",
    ),
)

# only rows still carrying the API's default text and no labels of their own (tests run it too)
BACKFILL = (
    "UPDATE products SET delivery_format_i18n = jsonb_build_object("
    "'en', CAST(:en AS text), 'zh-CN', CAST(:zh AS text)) "
    "WHERE delivery_format = :en AND delivery_separator = '----' "
    "AND delivery_format_i18n = '{}'::jsonb"
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE products ADD COLUMN delivery_format_i18n jsonb NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(
        "ALTER TABLE products ADD CONSTRAINT ck_products_delivery_format_i18n_object "
        "CHECK (jsonb_typeof(delivery_format_i18n) = 'object')"
    )
    # products is FORCE ROW LEVEL SECURITY: even the owner sees no rows without a pinned tenant,
    # so the backfill would silently update nothing. Lift FORCE for the backfill only and restore
    # it in the same transaction (as 0003 does for orders).
    op.execute("ALTER TABLE products NO FORCE ROW LEVEL SECURITY")
    for en, zh in DEFAULTS:
        op.execute(sa.text(BACKFILL).bindparams(en=en, zh=zh))
    op.execute("ALTER TABLE products FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE products DROP CONSTRAINT IF EXISTS ck_products_delivery_format_i18n_object"
    )
    op.execute("ALTER TABLE products DROP COLUMN IF EXISTS delivery_format_i18n")
