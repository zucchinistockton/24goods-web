"""Admin file library (owner 2026-12-11): a stable slug, many versions, one of them current.

The owner's reason for it, verbatim: *"the plugin may be updated, so it would be best if the
backend could manage updates to the ZIP file and version numbers … This way, we wouldn't have to
modify the product URL every time."* So the buyer-facing URL is
``/api/v1/downloads/<slug>/file`` and nothing in a product description changes when a new version
is uploaded.

Visibility is deliberately coarse: ``public`` (anyone with the link) or ``buyer`` (signed in to
this shop). A download is not a secret — it is a plugin or a guide; what the owner gates socially
("message customer service first") is the *link*, not the bytes.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound, Unauthorized, Validation
from app.core.i18n import pick
from app.core.scoped import get_scoped
from app.models import Attachment, DownloadFile, DownloadVersion, User
from app.modules.common.views import iso
from app.modules.uploads.processing import MAX_DOWNLOAD_BYTES, process_download
from app.modules.uploads.service import read_limited, store_attachment
from app.modules.uploads.storage import FileStore

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$")
VISIBILITY = ("public", "buyer")
STATUS = ("active", "disabled")
MAX_FILES = 100
MAX_VERSIONS = 30


def public_url(slug: str) -> str:
    return f"/api/v1/downloads/{slug}/file"


def _version_view(v: DownloadVersion, att: Attachment | None, current: bool) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "version": v.version,
        "notes": v.notes,
        "sha256": v.sha256,
        "bytes": att.bytes if att else 0,
        "mime": att.mime if att else "",
        "filename": (att.name if att else "") or "",
        "current": current,
        "created_at": iso(v.created_at),
    }


async def _attachments(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, Attachment]:
    if not ids:
        return {}
    rows = await db.scalars(select(Attachment).where(Attachment.id.in_(ids)))
    return {a.id: a for a in rows}


async def admin_views(db: AsyncSession, files: list[DownloadFile]) -> list[dict[str, Any]]:
    if not files:
        return []
    versions = list(
        await db.scalars(
            select(DownloadVersion)
            .where(DownloadVersion.file_id.in_([f.id for f in files]))
            .order_by(DownloadVersion.created_at.desc())
        )
    )
    atts = await _attachments(db, {v.attachment_id for v in versions})
    by_file: dict[uuid.UUID, list[DownloadVersion]] = {}
    for v in versions:
        by_file.setdefault(v.file_id, []).append(v)
    out = []
    for f in files:
        mine = by_file.get(f.id, [])
        out.append(
            {
                "id": str(f.id),
                "slug": f.slug,
                "title_i18n": f.title_i18n or {},
                "note_i18n": f.note_i18n or {},
                "visibility": f.visibility,
                "status": f.status,
                "url": public_url(f.slug),
                "versions": [
                    _version_view(v, atts.get(v.attachment_id), v.id == f.current_version_id)
                    for v in mine
                ],
                "created_at": iso(f.created_at),
                "updated_at": iso(f.updated_at),
            }
        )
    return out


async def view_of(db: AsyncSession, f: DownloadFile) -> dict[str, Any]:
    """One file's admin view, for the mutating endpoints.

    The refresh is not optional: ``updated_at`` is a server-side default, so it is unloaded on a
    row we just inserted or touched, and asyncio SQLAlchemy refuses implicit lazy IO.
    """
    await db.refresh(f)
    (view,) = await admin_views(db, [f])
    return view


async def list_files(db: AsyncSession) -> list[dict[str, Any]]:
    files = list(await db.scalars(select(DownloadFile).order_by(DownloadFile.created_at)))
    return await admin_views(db, files)


async def get_file(db: AsyncSession, tenant_id: uuid.UUID, file_id: uuid.UUID) -> DownloadFile:
    f = await get_scoped(db, DownloadFile, file_id, tenant_id)
    if f is None:
        raise NotFound("File not found")
    return f


async def create_file(
    db: AsyncSession,
    *,
    admin: User,
    slug: str,
    title_i18n: dict[str, str],
    note_i18n: dict[str, str],
    visibility: str,
    status: str,
) -> DownloadFile:
    if not SLUG.match(slug):
        raise Validation("slug must be 2-48 characters of a-z, 0-9 and -", code="bad_slug")
    taken = await db.scalar(select(DownloadFile.id).where(DownloadFile.slug == slug))
    if taken is not None:
        raise Conflict("That slug is already used", code="slug_taken")
    if (await db.scalar(select(func.count()).select_from(DownloadFile)) or 0) >= MAX_FILES:
        raise Validation(f"At most {MAX_FILES} files", code="too_many_files")
    f = DownloadFile(
        tenant_id=admin.tenant_id,
        slug=slug,
        title_i18n=title_i18n,
        note_i18n=note_i18n,
        visibility=visibility,
        status=status,
        created_by=admin.id,
    )
    db.add(f)
    await db.flush()
    return f


async def update_file(db: AsyncSession, f: DownloadFile, patch: dict[str, Any]) -> DownloadFile:
    """Everything but the slug: the slug IS the stable link, so it is write-once by design."""
    for key in ("title_i18n", "note_i18n", "visibility", "status"):
        if key in patch and patch[key] is not None:
            setattr(f, key, patch[key])
    await db.flush()
    return f


async def add_version(
    db: AsyncSession,
    store: FileStore,
    *,
    admin: User,
    f: DownloadFile,
    file: UploadFile,
    version: str,
    notes: str,
    make_current: bool = True,
) -> DownloadVersion:
    if not VERSION.match(version):
        raise Validation("version must be 1-32 characters of A-Z, a-z, 0-9 . _ + -")
    clash = await db.scalar(
        select(DownloadVersion.id).where(
            DownloadVersion.file_id == f.id, DownloadVersion.version == version
        )
    )
    if clash is not None:
        raise Conflict("That version already exists", code="version_taken")
    held = (
        await db.scalar(
            select(func.count()).select_from(DownloadVersion).where(DownloadVersion.file_id == f.id)
        )
        or 0
    )
    if held >= MAX_VERSIONS:
        raise Validation(f"At most {MAX_VERSIONS} versions per file; delete an old one")
    data = await read_limited(file, MAX_DOWNLOAD_BYTES)
    processed, name = process_download(data, file.filename)
    att = await store_attachment(
        db,
        store,
        tenant_id=admin.tenant_id,
        owner_id=admin.id,
        kind="download",
        processed=processed,
        purpose="download",
        is_public=False,  # served only through /downloads/<slug>/file, never /files/<id>
        name=name,
    )
    v = DownloadVersion(
        tenant_id=admin.tenant_id,
        file_id=f.id,
        version=version,
        attachment_id=att.id,
        sha256=hashlib.sha256(processed.data).hexdigest(),
        notes=notes[:300],
        created_by=admin.id,
    )
    db.add(v)
    await db.flush()
    if make_current or f.current_version_id is None:
        f.current_version_id = v.id
    await db.flush()
    return v


async def version_of(db: AsyncSession, f: DownloadFile, version_id: uuid.UUID) -> DownloadVersion:
    v = await db.scalar(
        select(DownloadVersion).where(
            DownloadVersion.id == version_id, DownloadVersion.file_id == f.id
        )
    )
    if v is None:
        raise NotFound("Version not found")
    return v


async def promote(db: AsyncSession, f: DownloadFile, v: DownloadVersion) -> None:
    """Roll forward or back: the link stays the same, the bytes behind it change."""
    f.current_version_id = v.id
    await db.flush()


async def _retire(db: AsyncSession, store: FileStore, atts: list[Attachment]) -> None:
    """Tombstone the rows and drop the bytes.

    ``app_api`` may not DELETE an attachment row (its grants are SELECT, INSERT and
    UPDATE(name, deleted_at)), so the repo's idiom is ``deleted_at`` + removing the file:
    ``/files/<id>`` already refuses a tombstoned row, and ``purge_deleted_media`` retries any
    file the store could not drop here.
    """
    now = datetime.now(timezone.utc)
    for att in atts:
        if att.deleted_at is None:
            att.deleted_at = now
    await db.flush()
    for att in atts:
        await store.delete(att.storage_key)


async def delete_version(
    db: AsyncSession, store: FileStore, f: DownloadFile, v: DownloadVersion
) -> None:
    if f.current_version_id == v.id:
        raise Validation("Promote another version before deleting the current one", code="current")
    att = await get_scoped(db, Attachment, v.attachment_id, f.tenant_id)
    await db.delete(v)
    await db.flush()
    await _retire(db, store, [att] if att is not None else [])


async def delete_file(db: AsyncSession, store: FileStore, f: DownloadFile) -> None:
    versions = list(
        await db.scalars(select(DownloadVersion).where(DownloadVersion.file_id == f.id))
    )
    atts = await _attachments(db, {v.attachment_id for v in versions})
    f.current_version_id = None
    await db.flush()
    for v in versions:
        await db.delete(v)
    await db.flush()
    await _retire(db, store, list(atts.values()))
    await db.delete(f)
    await db.flush()


# ---------------------------------------------------------------- buyer side


async def resolve(
    db: AsyncSession, slug: str, user: User | None
) -> tuple[DownloadFile, DownloadVersion, Attachment]:
    """The current version of an enabled download, or 404 — the same answer for "no such slug",
    "disabled" and "no version yet", so the library is not enumerable."""
    f = await db.scalar(select(DownloadFile).where(DownloadFile.slug == slug.lower()))
    if f is None or f.status != "active" or f.current_version_id is None:
        raise NotFound("Download not found")
    if f.visibility == "buyer" and user is None:
        # same answer as /files/<id>: the link is published by the shop, so say "sign in"
        raise Unauthorized("Authentication required")
    v = await get_scoped(db, DownloadVersion, f.current_version_id, f.tenant_id)
    att = await get_scoped(db, Attachment, v.attachment_id, f.tenant_id) if v is not None else None
    if v is None or att is None or att.deleted_at is not None:
        raise NotFound("Download not found")
    return f, v, att


def public_view(f: DownloadFile, v: DownloadVersion, att: Attachment, lang: str) -> dict[str, Any]:
    return {
        "slug": f.slug,
        "title": pick(f.title_i18n, lang) or f.slug,
        "note": pick(f.note_i18n, lang),
        "version": v.version,
        "filename": att.name or f.slug,
        "bytes": att.bytes,
        "mime": att.mime,
        "sha256": v.sha256,
        "url": public_url(f.slug),
        "updated_at": iso(v.created_at),
    }
