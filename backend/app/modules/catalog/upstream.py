"""Storefront availability of ``upstream_cdk`` products (review-v12 §4 "stock display").

"In stock" iff an enabled ``cdk`` offer of an enabled supplier whose breaker is closed exists for
the target and its last availability check (run by procurement) passed. Checkout re-checks this
cached state; it never calls a supplier. The displayed stock is the per-order cap
(``MAX_UPSTREAM_QTY``) or 0: there is no local pool to count.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import OutOfStock, Validation
from app.models import SupplierAccount, SupplierOffer
from app.modules.common.modes import MAX_UPSTREAM_QTY
from app.modules.orders.sms import stock as sms_stock


def _usable():  # type: ignore[no-untyped-def]
    return (
        SupplierOffer.enabled.is_(True),
        SupplierOffer.kind.in_(("cdk", "vcc", "direct")),
        SupplierOffer.last_check_ok.is_(True),
        SupplierAccount.enabled.is_(True),
        SupplierAccount.breaker_open.is_(False),
    )


def _base():  # type: ignore[no-untyped-def]
    return select(SupplierOffer.product_id, SupplierOffer.variant_id).join(
        SupplierAccount, SupplierAccount.id == SupplierOffer.supplier_id
    )


async def product_stock(db: AsyncSession, product_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Product level: available when any variant (or the variant-less target) is. An SMS product
    (ADR-057) shows the stock procurement computed for it."""
    ids = list(product_ids)
    if not ids:
        return {}
    rows = await db.execute(_base().where(SupplierOffer.product_id.in_(ids), *_usable()))
    ok = {pid for pid, _ in rows.all()}
    out = {pid: (MAX_UPSTREAM_QTY if pid in ok else 0) for pid in ids}
    out.update(await sms_stock(db, ids))
    return out


async def variant_stock(db: AsyncSession, variant_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    ids = list(variant_ids)
    if not ids:
        return {}
    rows = await db.execute(_base().where(SupplierOffer.variant_id.in_(ids), *_usable()))
    ok = {vid for _, vid in rows.all()}
    return {vid: (MAX_UPSTREAM_QTY if vid in ok else 0) for vid in ids}


async def target_available(
    db: AsyncSession, product_id: uuid.UUID, variant_id: uuid.UUID | None
) -> bool:
    sms = await sms_stock(db, [product_id])
    if product_id in sms:
        return variant_id is None and sms[product_id] > 0
    match = (
        SupplierOffer.variant_id == variant_id
        if variant_id is not None
        else SupplierOffer.variant_id.is_(None)
    )
    row = await db.scalar(
        _base().where(SupplierOffer.product_id == product_id, match, *_usable()).limit(1)
    )
    return row is not None


async def direct_product_for_page(
    db: AsyncSession, product_id: uuid.UUID, *, exclude_sandbox: bool = False
) -> str | None:
    """Which kind of account the PRODUCT PAGE must ask the buyer to connect: the one vendor
    product that every usable direct source of this product buys, whether those sources sit on
    the product or on one of its variants. ``None`` when they disagree or there are none, and the
    page then explains it generically.

    Deliberately not :func:`direct_target_product`: that one answers for ONE target and the order
    path depends on its exact match (a variant's offer must never answer for the variant-less
    target). The page has no variant chosen yet, and the page was asking it with ``variant_id``
    ``None`` - so for every product whose sources live on its variants, which is every region-
    priced one, the answer was always "not known". That was invisible while GPT was the only such
    product, because the checkout sheet falls back to the ChatGPT instructions; for Gemini the
    buyer would have been told to copy a ChatGPT session.
    """
    rows = await db.execute(
        _base()
        .add_columns(SupplierOffer.params)
        .where(
            SupplierOffer.product_id == product_id,
            SupplierOffer.kind == "direct",
            *_usable(),
            *((SupplierAccount.env != "sandbox",) if exclude_sandbox else ()),
        )
    )
    products = {str((params or {}).get("product")) for _pid, _vid, params in rows.all()}
    products.discard("None")
    return products.pop() if len(products) == 1 else None


async def direct_target_product(
    db: AsyncSession,
    product_id: uuid.UUID,
    variant_id: uuid.UUID | None,
    *,
    exclude_sandbox: bool = False,
) -> str:
    """The ONE vendor product (``gpt`` / ``claude`` / ``grok``) the enabled direct sources of this
    target buy, which decides what kind of account session checkout asks for. No usable source, or
    sources that disagree, is "not available" (never a guess)."""
    match = (
        SupplierOffer.variant_id == variant_id
        if variant_id is not None
        else SupplierOffer.variant_id.is_(None)
    )
    rows = await db.execute(
        _base()
        .add_columns(SupplierOffer.params)
        .where(
            SupplierOffer.product_id == product_id,
            match,
            SupplierOffer.kind == "direct",
            *_usable(),
            *((SupplierAccount.env != "sandbox",) if exclude_sandbox else ()),
        )
    )
    products = {str((params or {}).get("product")) for _pid, _vid, params in rows.all()}
    products.discard("None")
    if len(products) != 1:
        raise OutOfStock("Not available right now", extra={"product_id": str(product_id)})
    return products.pop()


async def require_upstream_stock(
    db: AsyncSession, product_id: uuid.UUID, variant_id: uuid.UUID | None, qty: int
) -> None:
    if qty > MAX_UPSTREAM_QTY:
        raise Validation(f"qty must be at most {MAX_UPSTREAM_QTY} for this product")
    if not await target_available(db, product_id, variant_id):
        raise OutOfStock("Not available right now", extra={"product_id": str(product_id)})
