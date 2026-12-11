from __future__ import annotations

import base64
import logging
import secrets
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import accesscode
from app.core.audit import audit
from app.core.config import Settings
from app.core.credvault import CredentialSealer
from app.core.db import tenant_session
from app.core.deps import Page
from app.core.errors import (
    InvalidState,
    NotFound,
    OutOfStock,
    PayViaCheckout,
    RateLimited,
    TooManyUnpaid,
    Unavailable,
    Validation,
)
from app.core.features import require_feature
from app.core.i18n import pick
from app.core.money import fmt, to_decimal
from app.core.ratelimit import release, reserve
from app.core.resources import Resources
from app.core.scoped import get_scoped, session_tenant
from app.core.settings_v5 import section
from app.core.storefront import Storefront
from app.models import (
    CardStock,
    Checkout,
    Conversation,
    Message,
    Order,
    Payment,
    Product,
    ProductVariant,
    Quote,
    Tenant,
    User,
)
from app.modules.catalog import preorder as preorder_svc
from app.modules.catalog import upstream, variants
from app.modules.catalog.service import claimable, get_active_product
from app.modules.chat import service as chat
from app.modules.chat.messages import (
    ensure_open_conversation,
    insert_message,
    order_card_messages,
    post_system,
)
from app.modules.common.buyerinput import normalize_value
from app.modules.common.modes import CODE_MODES, UPSTREAM_MODES
from app.modules.common.orderviews import latest_tickets, one_view, order_views  # noqa: F401
from app.modules.common.vcc import ensure_sellable
from app.modules.common.views import REVEALABLE, order_card_payload
from app.modules.content.site import tenant_settings
from app.modules.orders import direct as direct_svc
from app.modules.orders import halfcheck, paychannels
from app.modules.orders import sms as sms_svc
from app.modules.orders.events import add_event, snapshot
from app.modules.payments import usdt as usdt_svc
from app.modules.payments.channels import (
    channel_cfg,
    entry_cfg,
    fee_whole,
    is_usdt,
    split_amount,
)
from app.modules.promo import service as promo_svc
from app.modules.promo.service import PromoError, PromoLine
from app.modules.realtime.publish import publish_order
from app.modules.reseller.pricing import Pricer

log = logging.getLogger("app.orders")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_order_no() -> str:
    """ "G" + 12 base32 chars (60 random bits): non-sequential, not enumerable."""
    return "G" + base64.b32encode(secrets.token_bytes(8)).decode()[:12]


async def available_stock(
    db: AsyncSession, product_id: uuid.UUID, variant_id: uuid.UUID | None = None
) -> int:
    """Claimable cards of one stock pool: the variant's cards, or (``variant_id`` None) the
    product-level cards only. Pools are disjoint (#v11 audit M1): a variant-less order can never
    take or count a variant's cards; for a product without variants the two are the same."""
    stmt = select(func.count(CardStock.id)).where(
        CardStock.product_id == product_id,
        CardStock.variant_id == variant_id
        if variant_id is not None
        else CardStock.variant_id.is_(None),
        *claimable(),
    )
    return int(await db.scalar(stmt) or 0)


async def lock_manual_products(
    db: AsyncSession, tenant_id: uuid.UUID, product_ids: list[uuid.UUID]
) -> None:
    """Lock the given product rows in id order. Global lock order for order creation:
    buyer row -> products (sorted by id) -> promo row."""
    if product_ids:
        await db.execute(
            select(Product.id)
            .where(Product.id.in_(sorted(set(product_ids))), Product.tenant_id == tenant_id)
            .order_by(Product.id)
            .with_for_update()
        )


async def reserve_manual_stock(
    db: AsyncSession, tenant_id: uuid.UUID, product_id: uuid.UUID, qty: int
) -> int:
    """Manual products with a finite ``manual_stock``: decrement under the product row lock
    (no oversell between concurrent orders). NULL = unlimited. Returns the quantity actually
    reserved (0 when unlimited): the order stores it as ``stock_reserved`` and
    ``release_manual_stock`` gives back exactly that when the order is cancelled or expires."""
    stock = await db.scalar(
        select(Product.manual_stock)
        .where(
            Product.id == product_id,
            Product.tenant_id == tenant_id,
            Product.delivery_mode == "manual",
        )
        .with_for_update()
    )
    if stock is None:
        return 0
    if stock < qty:
        raise OutOfStock("Not enough stock", extra={"product_id": str(product_id)})
    await db.execute(
        update(Product)
        .where(Product.id == product_id, Product.tenant_id == tenant_id)
        .values(manual_stock=stock - qty)
    )
    return qty


async def reserved_auto_stock(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    product_id: uuid.UUID,
    variant_id: uuid.UUID | None = None,
) -> int:
    """Cards already promised to unpaid or paid-but-undelivered goods orders of this product
    (count-based reservation, derived from order status: expiry/cancel release it by
    themselves; delivered orders have already consumed their cards)."""
    stmt = select(func.coalesce(func.sum(Order.qty), 0)).where(
        Order.tenant_id == tenant_id,
        Order.product_id == product_id,
        Order.kind == "goods",
        Order.delivery_mode == "auto_card",
        Order.status.in_(("pending_payment", "paid")),
        # same disjoint pools as ``available_stock``
        Order.variant_id == variant_id if variant_id is not None else Order.variant_id.is_(None),
    )
    return int(await db.scalar(stmt) or 0)


async def require_auto_stock(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    product_id: uuid.UUID,
    qty: int,
    variant_id: uuid.UUID | None = None,
) -> None:
    """Caller holds the product row lock: free cards minus reservations must cover ``qty``
    (per variant when ``variant_id`` is given)."""
    free = await available_stock(db, product_id, variant_id) - await reserved_auto_stock(
        db, tenant_id, product_id, variant_id
    )
    if free < qty:
        raise OutOfStock("Not enough stock", extra={"product_id": str(product_id)})


async def release_manual_stock(db: AsyncSession, tenant_id: uuid.UUID, orders: list[Order]) -> None:
    """Give pending orders' reservations back (call once, at the single pending_payment ->
    cancelled/expired transition; paid orders keep it). Aggregated per product and applied
    in product id order (stable lock order, like ``apply_sold``)."""
    back: dict[uuid.UUID, int] = {}
    back_v: dict[uuid.UUID, int] = {}  # variant orders give back to the variant
    for o in orders:
        if o.product_id is not None and o.delivery_mode == "manual" and o.kind == "goods":
            if o.variant_id is not None:
                back_v[o.variant_id] = back_v.get(o.variant_id, 0) + o.stock_reserved
            else:
                back[o.product_id] = back.get(o.product_id, 0) + o.stock_reserved
            o.stock_reserved = 0  # idempotent: a second release gives back nothing
    # products first, then variants: the lock order every other path uses (#v11 audit M3)
    for pid in sorted(k for k in back if back[k] > 0):
        await db.execute(
            update(Product)
            .where(
                Product.id == pid, Product.tenant_id == tenant_id, Product.manual_stock.is_not(None)
            )
            .values(manual_stock=Product.manual_stock + back[pid])
        )
    for vid in sorted(k for k in back_v if back_v[k] > 0):
        await db.execute(
            update(ProductVariant)
            .where(
                ProductVariant.id == vid,
                ProductVariant.tenant_id == tenant_id,
                ProductVariant.manual_stock.is_not(None),
            )
            .values(manual_stock=ProductVariant.manual_stock + back_v[vid])
        )


def _with_upgrade(
    terms: dict[str, Any] | None, upgrade: dict[str, Any] | None
) -> dict[str, Any] | None:
    """An upgrade order keeps what the buyer paid for (owner 2026-11-22): the vendor quote and
    the credit against the list price; procurement reads it as the cost ceiling."""
    if not upgrade or "credit_minor" not in upgrade:
        return terms
    return {**(terms or {}), "upgrade": upgrade}


async def pays_difference(db: AsyncSession, tenant_id: uuid.UUID) -> bool:
    """Funding switch ``upgrade_pay_difference`` (default OFF: upgrades sell at the list price)."""
    from app.core import funding as fs

    raw = await db.scalar(select(Tenant.funding_settings).where(Tenant.id == tenant_id))
    return fs.normalize(raw)["upgrade_pay_difference"] is True


async def upgrade_price(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    product: Product,
    variant: ProductVariant | None,
    list_minor: int,
    upgrade: dict[str, Any],
) -> tuple[int, int]:
    """``(unit_minor, credit_minor)`` of an upgrade order: the vendor's USD difference x the
    shop's rate x (1 + the unit's markup), rounded like every recommended price (whole units,
    the shop's price ending), capped at the list price. No rate -> the list price (no credit)."""
    from app.core import costmodel as cm

    st = cm.from_tenant(await tenant_settings(db, tenant_id))
    per = cm.rate_for(st, product.currency)
    if per is None:
        return list_minor, 0
    markup = cm.target_markup(st, product.id, variant.id if variant else None)
    usd = Decimal(str(upgrade["usd"])) * (Decimal(1) + markup)
    unit = cm.recommend_minor(usd, per, st["round_step_minor"], st["price_ending"])
    unit = min(unit, list_minor)
    return unit, list_minor - unit


async def purchase_terms(
    db: AsyncSession, product_id: uuid.UUID | None, variant: ProductVariant | None = None
) -> dict[str, Any] | None:
    """Snapshot of the after-sales/subscription terms at purchase time (v8 F): the variant's
    where set, else the product's. ``None`` for non-product orders; null values inside mean
    "tenant default at delivery"."""
    if product_id is None:
        return None
    p = await get_scoped(db, Product, product_id, session_tenant(db))
    if p is None:
        return None
    return variants.effective_terms(p, variant)


def _with_preorder(
    terms: dict[str, Any] | None, pre: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The purchase snapshot plus the pre-order window the buyer accepted (U10)."""
    if pre is None:
        return terms
    return {**(terms or {}), "preorder": preorder_svc.snapshot(pre)}


async def count_payables(db: AsyncSession, buyer_id: uuid.UUID) -> int:
    """Open payables: pending single orders plus pending checkouts (a checkout's member
    orders do not count on their own)."""
    singles = await db.scalar(
        select(func.count(Order.id)).where(
            Order.buyer_id == buyer_id,
            Order.status == "pending_payment",
            Order.checkout_id.is_(None),
        )
    )
    checkouts = await db.scalar(
        select(func.count(Checkout.id)).where(
            Checkout.buyer_id == buyer_id, Checkout.status == "pending_payment"
        )
    )
    return int(singles or 0) + int(checkouts or 0)


async def tenant_order_limits(
    db: AsyncSession, settings: Settings, tenant_id: uuid.UUID
) -> tuple[int, int]:
    """(max pending orders, order timeout minutes): the tenant's Settings -> User defaults
    when it set them, else the process settings."""
    ts = await tenant_settings(db, tenant_id)
    explicit = ts.get("defaults") if isinstance(ts.get("defaults"), dict) else {}
    d = section(ts, "defaults")
    return (
        d["max_pending_orders"]
        if "max_pending_orders" in explicit
        else settings.max_pending_orders,
        d["order_timeout_minutes"]
        if "order_timeout_minutes" in explicit
        else settings.order_ttl_minutes,
    )


async def enforce_payables_cap(db: AsyncSession, settings: Settings, buyer: User) -> None:
    """Serialize creation per buyer (row lock), then cap open unpaid payables."""
    await db.execute(select(User.id).where(User.id == buyer.id).with_for_update())
    max_pending, _ttl = await tenant_order_limits(db, settings, buyer.tenant_id)
    cap = settings.max_pending_orders_instant if buyer.is_instant else max_pending
    if await count_payables(db, buyer.id) >= cap:
        raise TooManyUnpaid(
            f"At most {cap} unpaid orders; pay or wait for one to expire", extra={"max": str(cap)}
        )


async def create_order(
    db: AsyncSession,
    *,
    settings: Settings,
    buyer: User,
    title: str,
    amount_minor: int,
    currency: str,
    qty: int,
    delivery_mode: str,
    product_id: uuid.UUID | None,
    quote_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    ip: str | None,
    source: str | None = None,
    buyer_input: str | None = None,
    fee_permille: int | None = None,
    checkout_id: uuid.UUID | None = None,
    expires_at: datetime | None = None,
    enforce_cap: bool = True,
    kind: str = "goods",
    discount_minor: int = 0,
    promo_code_id: uuid.UUID | None = None,
    reseller_id: uuid.UUID | None = None,
    reseller_markup_minor: int = 0,
    variant: ProductVariant | None = None,
    direct: direct_svc.DirectSeal | None = None,
    cred_sealer: CredentialSealer | None = None,
    half_check_id: uuid.UUID | None = None,
    half_check_confirm: bool = False,
    preorder_ack: bool | None = None,
) -> tuple[Order, Message | None]:
    """Create a pending order. ``amount_minor`` is the SUBTOTAL (storefront markup included):
    the promo discount is subtracted and the channel fee added here, server-side
    (``fee = ceil((subtotal - discount) * permille / 1000)``); the order stores the applied
    rate. The one-time plaintext access code is left on ``order.access_code_plain``
    (never persisted, never logged)."""
    ensure_sellable(settings, delivery_mode)  # owner decision 2026-11-17: no virtual cards
    if (
        delivery_mode == "upstream_direct"
        and kind == "goods"
        and (direct is None or cred_sealer is None or qty != 1)
    ):
        # an order for a supplier-performed subscription is never created without the buyer's
        # sealed session (every caller other than buy-now has none)
        raise Validation("This product needs the account session", code="session_required")
    if (
        delivery_mode == "upstream_direct"
        and kind == "goods"
        and (direct is None or direct.preflight != "passed")
    ):
        # nor without the account pre-check before payment (review-v12 §24)
        raise Validation("The account check is required", code="preflight_required")
    if product_id is not None and delivery_mode == "upstream_sms" and kind == "goods":
        # ADR-057: one code per order, in stock, the buyer's daily limit (every creation path)
        await sms_svc.checkout_guard(db, buyer, product_id, qty)
    pre: dict[str, Any] | None = None
    if product_id is not None and delivery_mode == "manual" and kind == "goods":
        # pre-order (U10): the buyer confirmed the window before paying (buy-now and cart send
        # ``preorder_ack``; a staff-negotiated quote passes None and only snapshots it)
        pre = preorder_svc.active(await get_scoped(db, Product, product_id, buyer.tenant_id))
        if pre is not None and preorder_ack is False:
            raise Validation(
                "Please confirm the pre-order delivery window", code="preorder_ack_required"
            )
    if enforce_cap:
        await enforce_payables_cap(db, settings, buyer)
    half_claimed: uuid.UUID | None = None
    if (
        product_id is not None
        and delivery_mode in ("upstream_cdk", "upstream_direct")
        and kind == "goods"
    ):
        # half-price plans (plus_half, *_half) are never orderable without a passed check of this
        # buyer (check-then-order); every other path (cart, quote) passes none and is refused
        half_target = await halfcheck.requirement(
            db, buyer.tenant_id, product_id, variant.id if variant else None
        )
        if half_target is not None:
            half_claimed = await halfcheck.claim(
                db,
                buyer,
                half_check_id,
                product_id=product_id,
                variant_id=variant.id if variant else None,
                qty=qty,
                target=half_target,
                account_masked=direct.email_masked if direct is not None else None,
                confirm_manual=half_check_confirm,
            )
    stock_reserved = 0
    if product_id is not None and delivery_mode == "manual" and kind == "goods":
        if variant is not None:
            stock_reserved = await variants.reserve_variant_stock(
                db, buyer.tenant_id, variant.id, qty
            )
        else:
            stock_reserved = await reserve_manual_stock(db, buyer.tenant_id, product_id, qty)
    elif product_id is not None and delivery_mode in UPSTREAM_MODES and kind == "goods":
        # bought per unit from a supplier: no local stock to lock or reserve (review-v12);
        # only the cached availability and the per-order cap are checked
        await upstream.require_upstream_stock(db, product_id, variant.id if variant else None, qty)
    elif product_id is not None and delivery_mode == "auto_card" and kind == "goods":
        # lock order: buyer row (above) -> product row -> promo; same-row relock is a no-op
        await lock_manual_products(db, buyer.tenant_id, [product_id])
        await require_auto_stock(
            db, buyer.tenant_id, product_id, qty, variant.id if variant else None
        )
    shop = await tenant_settings(db, buyer.tenant_id)
    if fee_permille is None:
        # priced with the first channel the product allows (ADR-063); a cart passes its own rate
        cfg = entry_cfg(shop, await paychannels.for_products(db, buyer.tenant_id, [product_id]))
        if not cfg.enabled:
            raise Unavailable("Payment channel is not available")
        fee_permille = cfg.permille
    # MONEY: amount (gateway charge) = subtotal - discount + fee == DB CHECK ck_orders_amount_split
    fee, total = split_amount(amount_minor, fee_permille, discount_minor, fee_whole(shop))
    if expires_at is None:
        expires_at = utcnow() + timedelta(
            minutes=(await tenant_order_limits(db, settings, buyer.tenant_id))[1]
        )
    order_no = new_order_no()
    code = accesscode.generate()
    order = Order(
        tenant_id=buyer.tenant_id,
        order_no=order_no,
        access_code_hash=accesscode.digest(settings.lookup_secret(), order_no, code),
        source=source,
        buyer_id=buyer.id,
        product_id=product_id,
        quote_id=quote_id,
        conversation_id=conversation_id,
        title=title[:200],
        qty=qty,
        amount_minor=total,
        subtotal_minor=amount_minor,
        fee_minor=fee,
        fee_permille=fee_permille,
        checkout_id=checkout_id,
        buyer_input=buyer_input,
        currency=currency,
        status="pending_payment",
        version=1,
        delivery_mode=delivery_mode,
        expires_at=expires_at,
        kind=kind,
        discount_minor=discount_minor,
        promo_code_id=promo_code_id,
        reseller_id=reseller_id,
        reseller_markup_minor=reseller_markup_minor,
        stock_reserved=stock_reserved,
        terms=_with_upgrade(
            _with_preorder(await purchase_terms(db, product_id, variant), pre),
            direct.upgrade if direct is not None else None,
        ),
        variant_id=variant.id if variant else None,
        variant_name=pick(variant.name_i18n, buyer.locale)[:120] if variant else None,
    )
    db.add(order)
    await db.flush()
    if direct is not None and cred_sealer is not None:
        await direct_svc.store(db, cred_sealer, order, direct)  # sealed, never plaintext
    if half_claimed is not None:
        await halfcheck.attach(db, order.tenant_id, half_claimed, order.id)
    order.access_code_plain = code  # type: ignore[attr-defined]
    await add_event(db, order, None, "pending_payment", actor_id=buyer.id, reason="created")
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.created",
        actor_id=buyer.id,
        actor_role=buyer.role,
        target=f"order:{order.id}",
        after=snapshot(order),
        ip=ip,
        detail={
            "quote_id": str(quote_id) if quote_id else None,
            "source": source,
            "checkout_id": str(checkout_id) if checkout_id else None,
            "fee_permille": fee_permille,
            "kind": kind,
            "discount_minor": discount_minor,
            "reseller_id": str(reseller_id) if reseller_id else None,
            "reseller_markup_minor": reseller_markup_minor,
            **(
                {"variant_id": str(variant.id), "unit_price_minor": variant.price_minor}
                if variant
                else {}
            ),
            **({"buyer_input": True} if buyer_input else {}),  # never the value
            **({"direct_session": True} if direct is not None else {}),  # never the value
        },
    )
    msg = None
    if conversation_id is not None:
        msg, _ = await insert_message(
            db,
            tenant_id=order.tenant_id,
            conversation_id=conversation_id,
            sender_id=None,
            sender_role="system",
            type="order_card",
            payload=order_card_payload(order),
        )
    return order, msg


async def buy_now(
    db: AsyncSession,
    settings: Settings,
    buyer: User,
    product_id: uuid.UUID,
    qty: int,
    ip: str | None,
    source: str | None = None,
    buyer_input: str | None = None,
    promo_code: str | None = None,
    storefront: Storefront | None = None,
    variant_id: uuid.UUID | None = None,
    session: str | None = None,
    cred_sealer: CredentialSealer | None = None,
    redis: Any = None,
    half_check_id: uuid.UUID | None = None,
    half_check_confirm: bool = False,
    procurement: Any = None,
    share_session: bool = False,
    preorder_ack: bool = False,
) -> tuple[Order, Message | None]:
    product = await get_active_product(db, product_id)
    if product.delivery_mode == "upstream_direct" and storefront is not None:
        # a reseller storefront never takes a buyer's account session: the supplier secrets and
        # the funding card belong to the platform
        raise Validation(
            "This product is not sold on reseller storefronts", code="direct_not_on_storefront"
        )
    pricer = await Pricer.load(db, storefront)
    if pricer is not None and pricer.is_hidden(product.id):
        raise NotFound("Product not found")
    variant = await variants.resolve(db, buyer.tenant_id, product, variant_id)
    base = variant.price_minor if variant else product.price_minor
    # MONEY: the unit price is the server's (variant/base + storefront markup); never the client's.
    unit = pricer.unit(product, base) if pricer else base
    markup = pricer.markup(product, base) * qty if pricer else 0
    subtotal = unit * qty
    value = normalize_value(product.buyer_input, buyer_input)
    # ADR-063: no payable channel for this product = no order, decided before any vendor call
    if not entry_cfg(await tenant_settings(db, buyer.tenant_id), product.pay_channels).enabled:
        raise Unavailable("Payment channel is not available")
    direct = None
    if product.delivery_mode == "upstream_direct":
        # the buyer's account session: validated and sealed here, kept OUT of buyer_input
        direct = await direct_svc.prepare(
            db,
            cred_sealer,
            redis,
            settings.env == "prod",
            product_id=product.id,
            variant_id=variant.id if variant else None,
            qty=qty,
            session=session,
            share=share_session,
        )
        # every direct order: the vendor's account pre-check runs BEFORE the order exists, so a
        # logged-out session, an account that holds the plan or a vendor block stops here, never
        # after the buyer paid (review-v12 §24)
        direct = await direct_svc.preflight(
            db,
            cred_sealer,  # type: ignore[arg-type]  # prepare() refused a missing sealer
            procurement,
            settings.procurement_token,
            redis,
            user_id=buyer.id,
            user_role=buyer.role,
            tenant_id=buyer.tenant_id,
            product_id=product.id,
            variant_id=variant.id if variant else None,
            seal=direct,
            ip=ip,
        )
    del session
    if direct is not None and direct.upgrade:
        # an upgrade of the buyer's running plan costs the vendor only the difference. Owner
        # 2026-11-25: by default the buyer pays the FULL list price (no credit); with the funding
        # switch ``upgrade_pay_difference`` the buyer pays that difference + this unit's markup
        # (server-side, from the vendor's live quote, never above the list price; ADR-052). The
        # upgrade terms are kept either way: procurement uses the upgrade quote as its ceiling.
        if await pays_difference(db, buyer.tenant_id):
            unit, credit = await upgrade_price(
                db, buyer.tenant_id, product, variant, base, direct.upgrade
            )
        else:
            unit, credit = base, 0
        subtotal = unit * qty
        direct = replace(
            direct, upgrade={**direct.upgrade, "list_minor": base, "credit_minor": credit}
        )
    if (
        product.delivery_mode == "auto_card"
        and await available_stock(db, product.id, variant.id if variant else None) < qty
    ):
        raise OutOfStock("Not enough stock", extra={"product_id": str(product.id)})
    # lock order everywhere: buyer row (payables cap) -> product rows (sorted) -> promo row
    # (no deadlock between a buy-now and a checkout touching the same buyer/product/promo)
    await enforce_payables_cap(db, settings, buyer)
    if product.delivery_mode in ("manual", "auto_card"):
        await lock_manual_products(db, buyer.tenant_id, [product.id])
        if variant is not None:
            await variants.lock_variants(db, buyer.tenant_id, [variant.id])
    ev = None
    if promo_code and promo_code.strip():
        ts = await tenant_settings(db, buyer.tenant_id)
        require_feature(ts, "promo_codes")
        if storefront is not None:  # v5: no promo on reseller storefronts
            raise PromoError("promo_not_applicable")
        ev = await promo_svc.evaluate(
            db,
            tenant_id=buyer.tenant_id,
            user=buyer,
            code=promo_code,
            lines=[PromoLine(product.id, product.category, subtotal)],
            currency=product.currency,
            lock=True,  # promo row FOR UPDATE until commit: limits + reserve are atomic
        )
    conv_id = await chat.conversation_id_for_order(db, buyer)
    order, msg = await create_order(
        db,
        settings=settings,
        buyer=buyer,
        title=pick(product.title_i18n, buyer.locale),
        amount_minor=subtotal,
        currency=product.currency,
        qty=qty,
        delivery_mode=product.delivery_mode,
        product_id=product.id,
        quote_id=None,
        conversation_id=conv_id,
        ip=ip,
        source=source,
        buyer_input=value,
        discount_minor=ev.discount_minor if ev else 0,
        promo_code_id=ev.promo.id if ev else None,
        reseller_id=storefront.id if storefront else None,
        reseller_markup_minor=markup,
        enforce_cap=False,  # done above, before the promo lock
        variant=variant,
        direct=direct,
        cred_sealer=cred_sealer,
        half_check_id=half_check_id,
        half_check_confirm=half_check_confirm,
        preorder_ack=preorder_ack,
    )
    if ev is not None:
        await promo_svc.reserve(db, ev, buyer, order_id=order.id, ip=ip)
    await db.commit()
    return order, msg


def _parse_ref(ref: str) -> tuple[uuid.UUID | None, str | None]:
    try:
        return uuid.UUID(ref), None
    except ValueError:
        if len(ref) == 13 and ref.startswith("G") and ref[1:].isalnum():
            return None, ref.upper()
        raise NotFound("Order not found") from None


async def get_owned(db: AsyncSession, ref: str, user: User, *, lock: bool = False) -> Order:
    oid, order_no = _parse_ref(ref)
    stmt = select(Order).where(
        Order.id == oid if oid else Order.order_no == order_no, Order.tenant_id == user.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    order = await db.scalar(stmt)
    if order is None or order.buyer_id != user.id:
        raise NotFound("Order not found")
    return order


async def broadcast_order(
    res: Resources, db: AsyncSession, order: Order, msgs: list[Message] | None = None
) -> None:
    """Publish the order (+ any chat messages) to buyer and staff. Call after commit."""
    await db.refresh(order)
    buyer = await get_scoped(db, User, order.buyer_id, order.tenant_id)
    bview = await one_view(db, order, order.buyer_id, buyer.locale if buyer else "en")
    sview = await one_view(db, order, None, "en")
    await publish_order(res.redis, order.tenant_id, order.buyer_id, bview, sview)
    if order.conversation_id is None:
        return
    # Re-publish the order_card (same message id, fresh status/amount) + any new messages.
    cards = await order_card_messages(db, order.conversation_id, order.id)
    seen: set[int] = set()
    out: list[Message] = []
    for m in [*cards, *(msgs or [])]:
        if m is not None and m.id not in seen:
            seen.add(m.id)
            out.append(m)
    conv = await get_scoped(db, Conversation, order.conversation_id, order.tenant_id)
    if conv is not None:
        await chat.broadcast(res, db, conv, out)


async def list_own(db: AsyncSession, user: User, page: Page, lang: str = "en") -> dict[str, Any]:
    base = select(Order).where(Order.buyer_id == user.id)
    total = await db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        await db.scalars(
            base.order_by(Order.created_at.desc(), Order.id)
            .offset(page.offset)
            .limit(page.page_size)
        )
    )
    views = await order_views(db, rows, owner_id=user.id, lang=lang)
    await attach_service(db, user, views)
    return page.wrap(views, int(total))


async def attach_service(db: AsyncSession, user: User, views: list[dict[str, Any]]) -> None:
    """Fill ``service`` on the buyer's own order views (source or renewal order of a service)."""
    from app.modules.operations.service import buyer_service_map

    found = await buyer_service_map(
        db, user.tenant_id, user.id, [uuid.UUID(v["id"]) for v in views]
    )
    for v in views:
        v["service"] = found.get(uuid.UUID(v["id"]))


async def check_channel(
    db: AsyncSession, tenant_id: uuid.UUID, channel: str, allow: frozenset[str] | None
) -> int:
    """The channel's current surcharge permille; 503 when it is switched off, 422 when the
    item(s) being paid do not allow it (``allow``, ADR-063)."""
    cfg = channel_cfg(await tenant_settings(db, tenant_id), channel)
    if not cfg.enabled:
        raise Unavailable("Payment channel is not available")
    paychannels.require(channel, allow)
    return cfg.permille


async def pay_url(
    db: AsyncSession,
    res: Resources,
    ref: str,
    user: User,
    channel: str,
    ip: str | None = None,
    expected_binding: str | None = None,
) -> str:
    from app.modules.payments import gateways

    order = await get_owned(db, ref, user, lock=True)
    from app.modules.challenges.service import check_marker

    check_marker(order, None, expected_binding)
    if order.checkout_id is not None:
        # a member order is never paid on its own: its money only arrives via the checkout
        checkout_no = await db.scalar(
            select(Checkout.checkout_no).where(Checkout.id == order.checkout_id)
        )
        raise PayViaCheckout(
            "This order is part of a cart checkout; pay the checkout",
            extra={"checkout_no": checkout_no or ""},
        )
    if order.status != "pending_payment":
        raise InvalidState("Order is not awaiting payment")
    if order.expires_at is not None and order.expires_at <= utcnow():
        raise InvalidState("Order has expired")
    # an unpaid virtual-card order from before the stop (owner decision 2026-11-17) cannot be paid:
    # the card would be bought and the buyer could never see it
    ensure_sellable(res.settings, order.delivery_mode)
    await halfcheck.order_gate(db, order)
    usdt = is_usdt(channel)
    if usdt and not res.bepusdt.configured:
        raise Unavailable("Payment channel not configured")
    if not usdt and not await gateways.configured(db, res, user.tenant_id):
        raise Unavailable("Payment channel not configured")
    allow = await paychannels.for_products(db, order.tenant_id, [order.product_id])
    permille = await check_channel(db, order.tenant_id, channel, allow)
    if await db.scalar(select(Payment.id).where(Payment.order_id == order.id)):
        raise InvalidState("A payment was already received for this order")
    msg = None
    before_permille = order.fee_permille
    if permille != order.fee_permille:
        # Re-apply the chosen channel's fee (server side). A pay URL / USDT attempt issued for the
        # OLD amount stays payable at the gateway, but its notify no longer matches
        # order.amount_minor -> manual review (settle amount-mismatch path), never auto-fulfilled.
        before = snapshot(order)
        old_minor = order.amount_minor
        whole = fee_whole(await tenant_settings(db, order.tenant_id))
        fee, total = split_amount(order.subtotal_minor, permille, order.discount_minor, whole)
        order.fee_minor, order.fee_permille, order.amount_minor = fee, permille, total
        order.version += 1
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="order.fee_recomputed",
            actor_id=user.id,
            actor_role=user.role,
            target=f"order:{order.id}",
            before=before,
            after=snapshot(order),
            detail={"fee_permille": permille, "channel": channel, "was_channel": order.channel},
        )
        if total != old_minor:
            msg = await post_system(
                db,
                tenant_id=order.tenant_id,
                conversation_id=order.conversation_id,
                event="price_changed",
                order_id=str(order.id),
                amount=fmt(total),
                old_amount=fmt(old_minor),
                currency=order.currency,
                version=order.version,
            )
    if order.channel is not None and order.channel != channel:
        if permille == before_permille:  # fee unchanged: the switch itself is still audited
            await audit(
                db,
                tenant_id=order.tenant_id,
                action="order.channel_changed",
                actor_id=user.id,
                actor_role=user.role,
                target=f"order:{order.id}",
                before={"channel": order.channel},
                after={"channel": channel},
            )
        await usdt_svc.drop_attempt(res, order.order_no)  # the old USDT quote is void
    order.channel = channel
    if usdt:
        no, title, minor, cur = order.order_no, order.title, order.amount_minor, order.currency
        await db.commit()  # release the row lock before the gateway call
        await usdt_svc.start_attempt(
            res,
            no=no,
            title=title,
            amount_minor=minor,
            currency=cur,
            channel=channel,
            db=db,
            tid=order.tenant_id,
        )
        if msg is not None:
            await broadcast_order(res, db, order, [msg])
        return f"/pay/usdt/{no}"
    tid, no, title, minor, currency = (
        order.tenant_id,
        order.order_no,
        order.title,
        order.amount_minor,
        order.currency,
    )
    await db.commit()
    prepared = await gateways.prepare(
        db, res, tid=tid, no=no, title=title, amount_minor=minor, currency=currency, ip=ip
    )
    if prepared:
        url = prepared
    else:
        # Evidence first, committed below before the URL is returned (issue #32).
        await gateways.record_legacy_url(db, tid, no)
        url = res.zpay.build_pay_url(no, title, to_decimal(minor))
    await db.commit()
    if not prepared:
        await gateways.ensure_still_payable(db, tid, no)
    if msg is not None:
        await broadcast_order(res, db, order, [msg])
    return url


async def update_input(
    db: AsyncSession, ref: str, user: User, value: str | None, ip: str | None
) -> tuple[Order, Message | None]:
    """Buyer fixes the order information while the order is pending or paid (not delivered)."""
    order = await get_owned(db, ref, user, lock=True)
    if order.status not in ("pending_payment", "paid"):
        raise InvalidState("The order information can no longer be changed")
    product = (
        await db.scalar(
            select(Product).where(
                Product.id == order.product_id, Product.tenant_id == order.tenant_id
            )
        )
        if order.product_id
        else None
    )
    cfg = product.buyer_input if product else None
    if not (cfg and cfg.get("enabled")):
        raise Validation("This order has no order information", code="buyer_input_disabled")
    new = normalize_value(cfg, value)
    order.buyer_input = new
    order.version += 1
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.input_updated",
        actor_id=user.id,
        actor_role=user.role,
        target=f"order:{order.id}",
        ip=ip,
        detail={"buyer_input": True},  # never the value
    )
    msg = None
    if order.status == "paid":  # CS already acted on the first value: tell them it changed
        conv_id = order.conversation_id or await ensure_open_conversation(
            db, tenant_id=order.tenant_id, buyer_id=order.buyer_id
        )
        order.conversation_id = conv_id
        msg, _ = await insert_message(
            db,
            tenant_id=order.tenant_id,
            conversation_id=conv_id,
            sender_id=order.buyer_id,
            sender_role="buyer",
            type="order_card",
            payload={**order_card_payload(order), "event": "order_input_updated"},
            client_msg_id=f"order-input:{order.id}:{order.version}",
        )
    await db.commit()
    return order, msg


async def confirm(
    db: AsyncSession, ref: str, user: User, ip: str | None
) -> tuple[Order, Message | None]:
    order = await get_owned(db, ref, user, lock=True)
    if order.status != "delivered":
        raise InvalidState("Only delivered orders can be confirmed")
    before = snapshot(order)
    order.status = "completed"
    order.completed_at = utcnow()
    order.version += 1
    await add_event(db, order, "delivered", "completed", actor_id=user.id, reason="buyer_confirmed")
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.completed",
        actor_id=user.id,
        actor_role=user.role,
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        ip=ip,
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="completed",
        order_id=str(order.id),
    )
    await db.commit()
    return order, msg


async def rotate_access_code(
    db: AsyncSession, settings: Settings, ref: str, user: User, ip: str | None
) -> str:
    order = await get_owned(db, ref, user, lock=True)
    code = accesscode.generate()
    order.access_code_hash = accesscode.digest(settings.lookup_secret(), order.order_no, code)
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.access_code_rotated",
        actor_id=user.id,
        actor_role=user.role,
        target=f"order:{order.id}",
        ip=ip,
    )
    await db.commit()
    return code


async def reveal(res: Resources, order: Order, user: User) -> list[dict[str, str]]:
    """Reveal an order's codes for its buyer. Returns ``[{id, code}]``."""
    return await reveal_for(res, order, user.id)


async def reveal_for(res: Resources, order: Order, buyer_id: uuid.UUID) -> list[dict[str, str]]:
    user = SimpleNamespace(id=buyer_id)
    if not (
        order.buyer_id == buyer_id
        and order.delivery_mode in CODE_MODES
        and order.delivery_mode != "upstream_vcc"  # owner decision 2026-11-17: never shown
        and order.status in REVEALABLE
    ):
        raise InvalidState("Nothing to reveal for this order")
    token = res.settings.internal_token
    if not token:
        raise Unavailable("Delivery service not configured")
    s = res.settings
    ok, reset = await reserve(
        res.redis,
        "reveal:buyer:api",
        str(user.id),
        order.qty,
        s.reveal_per_buyer_cards,
        s.reveal_per_buyer_window_s,
    )
    if not ok:
        raise RateLimited(retry_after=reset, message="Too many codes revealed recently")
    try:
        return await _call_reveal(res, order, user, token)
    except Exception:
        # nothing was revealed: give the buyer's budget back
        await release(
            res.redis, "reveal:buyer:api", str(user.id), order.qty, s.reveal_per_buyer_window_s
        )
        raise


async def _call_reveal(
    res: Resources, order: Order, user: SimpleNamespace | User, token: str
) -> list[dict[str, str]]:
    try:
        resp = await res.delivery.post(
            "/internal/reveal",
            json={"order_id": str(order.id), "buyer_id": str(user.id)},
            headers={"X-Internal-Token": token},
        )
    except httpx.HTTPError as exc:
        log.error("delivery service unreachable error=%s", type(exc).__name__)
        raise Unavailable("Delivery service unavailable") from None
    if resp.status_code == 200:
        data = resp.json()
        cards = data.get("cards")
        if not isinstance(cards, list):
            raise Unavailable("Delivery service error")
        return [{"id": str(c["id"]), "code": str(c["code"])} for c in cards]
    if resp.status_code == 429:
        raise RateLimited(retry_after=int(resp.headers.get("Retry-After", "3600")))
    if resp.status_code in (403, 404):
        raise NotFound("Order not found")
    if resp.status_code == 409:
        raise InvalidState("Nothing to reveal for this order")
    raise Unavailable("Delivery service unavailable")


async def _expire_order(db: AsyncSession, tid: uuid.UUID, order: Order) -> Message | None:
    before = snapshot(order)
    order.status = "expired"
    order.version += 1
    await add_event(
        db, order, "pending_payment", "expired", actor_kind="system", reason="payment_timeout"
    )
    await audit(
        db,
        tenant_id=tid,
        action="order.expired",
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
    )
    return await post_system(
        db,
        tenant_id=tid,
        conversation_id=order.conversation_id,
        event="expired",
        order_id=str(order.id),
    )


async def expire_pending(
    maker: async_sessionmaker[AsyncSession], res: Resources | None = None
) -> int:
    """Expire pending checkouts (with their orders), pending single orders and offered
    quotes past their ``expires_at``."""
    async with tenant_session(maker, None) as s:
        tenant_ids = list(await s.scalars(select(Tenant.id)))
    total = 0
    for tid in tenant_ids:
        async with tenant_session(maker, tid) as db:
            now = utcnow()
            rows: list[Order] = []
            msgs: dict[uuid.UUID, Message | None] = {}
            checkouts = list(
                await db.scalars(
                    select(Checkout)
                    .where(Checkout.status == "pending_payment", Checkout.expires_at < now)
                    .order_by(Checkout.id)
                    .with_for_update(skip_locked=True)
                    .limit(200)
                )
            )
            for co in checkouts:  # checkout first, then its orders ORDER BY id
                members = list(
                    await db.scalars(
                        select(Order)
                        .where(Order.checkout_id == co.id, Order.status == "pending_payment")
                        .order_by(Order.id)
                        .with_for_update()
                    )
                )
                co.status = "expired"
                await promo_svc.release(  # reserved -> released
                    db,
                    checkout_id=co.id,
                    tenant_id=tid,
                    expect=co.promo_code_id is not None,
                )
                await audit(
                    db,
                    tenant_id=tid,
                    action="checkout.expired",
                    target=f"checkout:{co.id}",
                    before={"status": "pending_payment"},
                    after={"status": "expired"},
                )
                for order in members:
                    msgs[order.id] = await _expire_order(db, tid, order)
                    rows.append(order)
            singles = list(
                await db.scalars(
                    select(Order)
                    .where(
                        Order.status == "pending_payment",
                        Order.expires_at < now,
                        Order.checkout_id.is_(None),  # members expire with their checkout
                    )
                    .with_for_update(skip_locked=True)
                    .limit(500)
                )
            )
            for order in singles:
                await promo_svc.release(  # reserved -> released
                    db,
                    order_id=order.id,
                    tenant_id=tid,
                    expect=order.promo_code_id is not None,
                )
                msgs[order.id] = await _expire_order(db, tid, order)
                rows.append(order)
            await release_manual_stock(db, tid, rows)
            expired_quotes = (
                await db.execute(
                    update(Quote)
                    .where(Quote.status == "offered", Quote.expires_at < now)
                    .values(status="expired", updated_at=func.now())
                    .returning(Quote.conversation_id, Quote.message_id)
                )
            ).all()
            await db.commit()
            total += len(rows)
            if res is not None:
                for order in rows:
                    await broadcast_order(res, db, order, [msgs.get(order.id)])
                # quote cards: same message id re-published with status "expired"
                for conv_id, message_id in expired_quotes:
                    conv = await get_scoped(db, Conversation, conv_id, tid)
                    card = await get_scoped(db, Message, message_id, tid) if message_id else None
                    if conv is not None and card is not None:
                        await chat.broadcast(res, db, conv, [card])
    return total
