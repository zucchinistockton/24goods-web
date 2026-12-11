"""Buyer side of the file library: metadata, and the bytes behind a stable slug."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import client_ip, get_db, get_lang, get_res, optional_user
from app.core.errors import NotFound
from app.core.ratelimit import enforce
from app.core.resources import Resources
from app.models import User
from app.modules.downloads import service
from app.modules.uploads.router import get_store
from app.modules.uploads.storage import FileStore

router = APIRouter(tags=["downloads"])


@router.get("/downloads/{slug}")
async def download_info(
    slug: str,
    lang: str = Depends(get_lang),
    user: User | None = Depends(optional_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """What a product page shows next to the link: name, version, size, checksum."""
    f, v, att = await service.resolve(db, slug, user)
    return service.public_view(f, v, att, lang)


@router.get("/downloads/{slug}/file")
async def download_file(
    slug: str,
    user: User | None = Depends(optional_user),
    db: AsyncSession = Depends(get_db),
    res: Resources = Depends(get_res),
    store: FileStore = Depends(get_store),
    ip: str | None = Depends(client_ip),
) -> FileResponse:
    """The stable URL. Always an attachment, never rendered: these are ZIPs, CRXs and PDFs."""
    await enforce(res.redis, "download", str(user.id) if user else (ip or "anon"), 30, 600)
    f, v, att = await service.resolve(db, slug, user)
    path = store.path_for(att.storage_key)
    if not path.is_file():
        raise NotFound("Download not found")
    name = att.name or f"{f.slug}.bin"
    return FileResponse(
        path,
        media_type=att.mime,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name),
            # the slug is stable but its bytes change: revalidate instead of caching for a day
            "Cache-Control": "private, max-age=0, must-revalidate",
            "X-Download-Version": v.version,
        },
    )
