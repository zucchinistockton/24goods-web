"""Admin file library (owner 2026-12-11): a stable slug whose current version can be replaced.

A buyer's link points at the slug, never at an upload, so updating the plugin ZIP does not mean
editing every product that links to it. See migration ``0049_downloads``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, created_at, updated_at, uuid_pk


class DownloadFile(Base):
    __tablename__ = "download_files"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    slug: Mapped[str] = mapped_column(String(48))
    title_i18n: Mapped[dict[str, Any]] = mapped_column(default=dict)
    note_i18n: Mapped[dict[str, Any]] = mapped_column(default=dict)
    visibility: Mapped[str] = mapped_column(String(16), default="buyer")  # public | buyer
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | disabled
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("download_versions.id", use_alter=True, ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class DownloadVersion(Base):
    __tablename__ = "download_versions"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("download_files.id", ondelete="CASCADE"))
    version: Mapped[str] = mapped_column(String(32))
    attachment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("attachments.id"))
    sha256: Mapped[str] = mapped_column(String(64))
    notes: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at()
