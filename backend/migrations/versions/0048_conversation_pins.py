"""Pin a conversation to the top of your own list: ``conversation_pins`` (owner 2026-12-11).

An automatic order notification bumps ``conversations.updated_at``, so a thread that matters (a
customer-service case, an after-sales thread, a buyer being followed up) slides down a list
ordered by activity. A pin is **per viewer**, not per thread: two agents disagree about what is
urgent, and a buyer's pin is their own. Hence a join table rather than a column on
``conversations`` — and note this is a different thing from a pinned MESSAGE inside a thread,
which lives in ``messages.payload.pinned``.

``user_id`` is the viewer (buyer or staff); the API checks that they may see the conversation
before it writes a row, so the table carries no role. The primary key makes pinning idempotent.
Only ``app_api`` touches it.

Revision ID: 0048_conversation_pins
Revises: 0047_dedicated_card_hold
"""

from __future__ import annotations

from alembic import op

revision = "0048_conversation_pins"
down_revision = "0047_dedicated_card_hold"
branch_labels = None
depends_on = None

PRED = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"

UP = [
    """CREATE TABLE conversation_pins (
        tenant_id uuid NOT NULL REFERENCES tenants(id),
        conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (conversation_id, user_id)
    )""",
    # the list query reads "my pins" for one viewer, newest pin first
    "CREATE INDEX ix_conversation_pins_user ON conversation_pins (user_id, created_at DESC)",
    "ALTER TABLE conversation_pins ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE conversation_pins FORCE ROW LEVEL SECURITY",
    f"CREATE POLICY tenant_isolation ON conversation_pins USING ({PRED}) WITH CHECK ({PRED})",
    "REVOKE ALL ON conversation_pins FROM PUBLIC",
    "GRANT SELECT, INSERT, DELETE ON conversation_pins TO app_api",
]

DOWN = ["DROP TABLE IF EXISTS conversation_pins"]


def upgrade() -> None:
    for sql in UP:
        op.execute(sql)


def downgrade() -> None:
    for sql in DOWN:
        op.execute(sql)
