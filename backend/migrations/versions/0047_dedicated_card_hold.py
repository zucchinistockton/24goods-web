"""Dedicated cards are frozen, not deleted (ADR-066): ``procurement_jobs.card_hold_until``.

A zzshu order's dedicated card used to be deleted the moment the order ended (ADR-054). The owner
asked for a hold instead (2026-12-11): the card is refunded and FROZEN, so it refuses any later
charge while a late refund from the vendor can still land on it, and the engine deletes it when
the hold is over. ``card_hold_until`` is when that is (NULL = nothing held: deleted, or never
opened); the partial index is the sweeper's queue.

The hold itself is the funding setting ``zzshu_card_hold_days`` (default 7, 0 = the old
behaviour). No grant is added: ``app_procurement`` holds table-level UPDATE on
``procurement_jobs`` and ``app_api`` (the console) only reads it.

Revision ID: 0047_dedicated_card_hold
Revises: 0046_product_pay_channels
"""

from __future__ import annotations

from alembic import op

revision = "0047_dedicated_card_hold"
down_revision = "0046_product_pay_channels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE procurement_jobs ADD COLUMN card_hold_until timestamptz")
    op.execute(
        "CREATE INDEX ix_procurement_jobs_card_hold ON procurement_jobs (card_hold_until) "
        "WHERE card_hold_until IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_procurement_jobs_card_hold")
    op.execute("ALTER TABLE procurement_jobs DROP COLUMN IF EXISTS card_hold_until")
