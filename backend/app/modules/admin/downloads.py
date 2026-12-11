"""Admin file library (owner 2026-12-11): CRUD + version uploads.

Admin only (not every agent): an upload here becomes a public download link, and a bad binary
behind a trusted link is the worst outcome this feature can produce. Every mutation is audited.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.deps import client_ip, get_db, get_res, require_admin
from app.core.ratelimit import enforce
from app.core.resources import Resources
from app.models import User
from app.modules.downloads import service
from app.modules.uploads.storage import FileStore

router = APIRouter(prefix="/admin/downloads", tags=["admin"])

LOCALES = ("en", "zh-CN")


def _i18n(v: dict[str, str] | None, limit: int) -> dict[str, str] | None:
    if v is None:
        return None
    if set(v) - set(LOCALES):
        raise ValueError("only 'en' and 'zh-CN' keys are allowed")
    out = {k: (x or "").strip() for k, x in v.items()}
    if any(len(x) > limit for x in out.values()):
        raise ValueError(f"at most {limit} characters")
    return out


class DownloadIn(BaseModel):
    slug: str = Field(max_length=48)
    title_i18n: dict[str, str] = Field(default_factory=dict)
    note_i18n: dict[str, str] = Field(default_factory=dict)
    visibility: Literal["public", "buyer"] = "buyer"
    status: Literal["active", "disabled"] = "active"

    @field_validator("slug")
    @classmethod
    def _s(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("title_i18n")
    @classmethod
    def _t(cls, v: dict[str, str]) -> dict[str, str]:
        return _i18n(v, 80) or {}

    @field_validator("note_i18n")
    @classmethod
    def _n(cls, v: dict[str, str]) -> dict[str, str]:
        return _i18n(v, 300) or {}


class DownloadPatch(BaseModel):
    """The slug is write-once: it is the stable URL the product descriptions point at."""

    title_i18n: dict[str, str] | None = None
    note_i18n: dict[str, str] | None = None
    visibility: Literal["public", "buyer"] | None = None
    status: Literal["active", "disabled"] | None = None

    @field_validator("title_i18n")
    @classmethod
    def _t(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _i18n(v, 80)

    @field_validator("note_i18n")
    @classmethod
    def _n(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _i18n(v, 300)


def _store(res: Resources) -> FileStore:
    return FileStore(res.settings.upload_dir)


@router.get("")
async def list_downloads(
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return {"items": await service.list_files(db)}


@router.post("")
async def create_download(
    body: DownloadIn,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    f = await service.create_file(
        db,
        admin=admin,
        slug=body.slug,
        title_i18n=body.title_i18n,
        note_i18n=body.note_i18n,
        visibility=body.visibility,
        status=body.status,
    )
    await audit(
        db,
        tenant_id=admin.tenant_id,
        action="download.created",
        actor_id=admin.id,
        actor_role=admin.role,
        target=f"download:{f.id}",
        after={"slug": f.slug, "visibility": f.visibility, "status": f.status},
        ip=client_ip(request),
    )
    await db.commit()
    return await service.view_of(db, f)


@router.patch("/{file_id}")
async def update_download(
    file_id: uuid.UUID,
    body: DownloadPatch,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    f = await service.get_file(db, admin.tenant_id, file_id)
    before = {"visibility": f.visibility, "status": f.status}
    await service.update_file(db, f, body.model_dump(exclude_unset=True))
    await audit(
        db,
        tenant_id=admin.tenant_id,
        action="download.updated",
        actor_id=admin.id,
        actor_role=admin.role,
        target=f"download:{f.id}",
        before=before,
        after={"visibility": f.visibility, "status": f.status},
        ip=client_ip(request),
    )
    await db.commit()
    return await service.view_of(db, f)


@router.post("/{file_id}/versions")
async def add_version(
    file_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    version: str = Form(...),
    notes: str = Form(""),
    make_current: bool = Form(True),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    res: Resources = Depends(get_res),
) -> dict:
    """Upload a new version of this file. ZIP / CRX / PDF / UTF-8 text, ≤20 MB, sniffed by magic
    bytes; the buyer's link does not change."""
    await enforce(res.redis, "download:upload", str(admin.id), 30, 3600)
    f = await service.get_file(db, admin.tenant_id, file_id)
    v = await service.add_version(
        db,
        _store(res),
        admin=admin,
        f=f,
        file=file,
        version=version.strip(),
        notes=notes,
        make_current=make_current,
    )
    await audit(
        db,
        tenant_id=admin.tenant_id,
        action="download.version_added",
        actor_id=admin.id,
        actor_role=admin.role,
        target=f"download:{f.id}",
        after={"version": v.version, "sha256": v.sha256, "current": f.current_version_id == v.id},
        ip=client_ip(request),
    )
    await db.commit()
    return await service.view_of(db, f)


@router.post("/{file_id}/versions/{version_id}/current")
async def promote_version(
    file_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    f = await service.get_file(db, admin.tenant_id, file_id)
    before = str(f.current_version_id)
    v = await service.version_of(db, f, version_id)
    await service.promote(db, f, v)
    await audit(
        db,
        tenant_id=admin.tenant_id,
        action="download.version_promoted",
        actor_id=admin.id,
        actor_role=admin.role,
        target=f"download:{f.id}",
        before={"current_version_id": before},
        after={"current_version_id": str(v.id), "version": v.version},
        ip=client_ip(request),
    )
    await db.commit()
    return await service.view_of(db, f)


@router.delete("/{file_id}/versions/{version_id}")
async def remove_version(
    file_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    res: Resources = Depends(get_res),
) -> dict:
    f = await service.get_file(db, admin.tenant_id, file_id)
    v = await service.version_of(db, f, version_id)
    label = v.version
    await service.delete_version(db, _store(res), f, v)
    await audit(
        db,
        tenant_id=admin.tenant_id,
        action="download.version_deleted",
        actor_id=admin.id,
        actor_role=admin.role,
        target=f"download:{f.id}",
        before={"version": label},
        ip=client_ip(request),
    )
    await db.commit()
    return await service.view_of(db, f)


@router.delete("/{file_id}", status_code=204)
async def remove_download(
    file_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    res: Resources = Depends(get_res),
) -> Response:
    """Deletes the entry, every version and the stored bytes. Any published link stops working —
    disabling (``status``) is the reversible option."""
    f = await service.get_file(db, admin.tenant_id, file_id)
    slug = f.slug
    await service.delete_file(db, _store(res), f)
    await audit(
        db,
        tenant_id=admin.tenant_id,
        action="download.deleted",
        actor_id=admin.id,
        actor_role=admin.role,
        target=f"download:{file_id}",
        before={"slug": slug},
        ip=client_ip(request),
    )
    await db.commit()
    return Response(status_code=204)
