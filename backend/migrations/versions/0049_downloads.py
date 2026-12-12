"""Admin file library with versions: ``download_files`` + ``download_versions`` (owner 2026-12-11).

The owner wants to hand buyers a plugin ZIP or a PDF guide from the product details, and to
replace it when the plugin is updated **without editing the product every time**. So the stable
thing a link points at is a *slug*; each upload is a version, and one version is current. Rolling
back is promoting an older row.

Bytes live where every other upload lives (``attachments`` + the random-key file store), so the
hostile-upload rules, the purge job and the per-tenant isolation are the ones we already have.
Only ``app_api`` touches these tables; the delivery worker has no business here.

Revision ID: 0049_downloads
Revises: 0048_conversation_pins
"""

from __future__ import annotations

from alembic import op

revision = "0049_downloads"
down_revision = "0048_conversation_pins"
branch_labels = None
depends_on = None

PRED = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"

TABLES = ("download_files", "download_versions")

UP = [
    # library bytes are attachments too, but neither a chat kind nor a chat/product/delivery
    # purpose: a distinct pair keeps them out of the chat-attach guard and the message routes.
    "ALTER TABLE attachments DROP CONSTRAINT IF EXISTS attachments_kind_check",
    "ALTER TABLE attachments ADD CONSTRAINT attachments_kind_check "
    "CHECK (kind IN ('image', 'voice', 'file', 'download'))",
    "ALTER TABLE attachments DROP CONSTRAINT IF EXISTS attachments_purpose_check",
    "ALTER TABLE attachments ADD CONSTRAINT attachments_purpose_check "
    "CHECK (purpose IN ('chat', 'product', 'delivery', 'download'))",
    """CREATE TABLE download_files (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id),
        slug varchar(48) NOT NULL,
        title_i18n jsonb NOT NULL DEFAULT '{}'::jsonb,
        note_i18n jsonb NOT NULL DEFAULT '{}'::jsonb,
        -- public: anyone with the link; buyer: a signed-in buyer of this shop
        visibility varchar(16) NOT NULL DEFAULT 'buyer',
        status varchar(16) NOT NULL DEFAULT 'active',
        current_version_id uuid,
        created_by uuid REFERENCES users(id),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    )""",
    # the slug is the stable part of the URL: one per shop, and it never changes
    "CREATE UNIQUE INDEX uq_download_files_slug ON download_files (tenant_id, slug)",
    """CREATE TABLE download_versions (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES tenants(id),
        file_id uuid NOT NULL REFERENCES download_files(id) ON DELETE CASCADE,
        version varchar(32) NOT NULL,
        attachment_id uuid NOT NULL REFERENCES attachments(id),
        sha256 char(64) NOT NULL,
        notes varchar(300) NOT NULL DEFAULT '',
        created_by uuid REFERENCES users(id),
        created_at timestamptz NOT NULL DEFAULT now()
    )""",
    "CREATE UNIQUE INDEX uq_download_versions ON download_versions (file_id, version)",
    "CREATE INDEX ix_download_versions_file ON download_versions (file_id, created_at DESC)",
    # set after the version exists; ON DELETE SET NULL so deleting the current version is possible
    """ALTER TABLE download_files
        ADD CONSTRAINT fk_download_files_current
        FOREIGN KEY (current_version_id) REFERENCES download_versions(id) ON DELETE SET NULL""",
]

for _t in TABLES:
    UP += [
        f"ALTER TABLE {_t} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {_t} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {_t} USING ({PRED}) WITH CHECK ({PRED})",
        f"REVOKE ALL ON {_t} FROM PUBLIC",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {_t} TO app_api",
    ]

DOWN = [
    "DROP TABLE IF EXISTS download_versions CASCADE",
    "DROP TABLE IF EXISTS download_files CASCADE",
    # the rows have to go before the narrower constraints come back; this leaves their bytes in
    # the file store (a downgrade is a dev operation, not something to run on prod with data).
    "DELETE FROM attachments WHERE purpose = 'download' OR kind = 'download'",
    "ALTER TABLE attachments DROP CONSTRAINT IF EXISTS attachments_kind_check",
    "ALTER TABLE attachments ADD CONSTRAINT attachments_kind_check "
    "CHECK (kind IN ('image', 'voice', 'file'))",
    "ALTER TABLE attachments DROP CONSTRAINT IF EXISTS attachments_purpose_check",
    "ALTER TABLE attachments ADD CONSTRAINT attachments_purpose_check "
    "CHECK (purpose IN ('chat', 'product', 'delivery'))",
]


def upgrade() -> None:
    for sql in UP:
        op.execute(sql)


def downgrade() -> None:
    for sql in DOWN:
        op.execute(sql)
