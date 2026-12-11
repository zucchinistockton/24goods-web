"""Cart quote + combined checkout (docs/review-v4.md §2).

One checkout = one order per cart line (each with its own order_no, access code and fee)
+ one ``checkouts`` row paid in ONE gateway transaction (``out_trade_no = checkout_no``).
"""

from __future__ import annotations

import base64
import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.config import Settings
from app.core.errors import (
    ApiError,
    ChannelUnavailable,
    InvalidState,
    NotFound,
    OutOfStock,
    Unavailable,
    Validation,
)
from app.core.features import require_feature
from app.core.i18n import pick
from app.core.money import fmt, to_decimal
from app.core.resources import Resources
from app.core.storefront import Storefront
from app.models import Checkout, Order, Payment, Product, User
from app.modules.catalog import preorder as preorder_svc
from app.modules.catalog import variants as variants_svc
from app.modules.catalog.service import product_stock
from app.modules.chat import service as chat
from app.modules.chat.messages import post_system
from app.modules.common.buyerinput import is_enabled, normalize_value
from app.modules.common.modes import STOCKED_MODES
from app.modules.common.orderviews import channel_totals_view, order_views
from app.modules.common.vcc import ensure_sellable, vcc_sales_enabled
from app.modules.common.views import iso
from app.modules.content.site import tenant_settings
from app.modules.orders import halfcheck, paychannels
from app.modules.orders.service import (
    broadcast_order,
    check_channel,
    create_order,
    enforce_payables_cap,
    lock_manual_products,
    require_auto_stock,
    tenant_order_limits,
    utcnow,
)
from app.modules.payments import usdt as usdt_svc
from app.modules.payments.channels import (
    channel_by_id,
    fee_rate,
    fee_whole,
    intersect,
    is_usdt,
    split_amount,
    totals_by_channel,
)
from app.modules.promo import service as promo_svc
from app.modules.promo.service import PromoError, PromoLine
from app.modules.reseller.pricing import Pricer

MAX_LINES = 20
MAX_QTY = 10


def new_checkout_no() -> str:
    """ "C" + 12 base32 chars (60 random bits)."""
    return "C" + base64.b32encode(secrets.token_bytes(8)).decode()[:12]


# ------------------------------------------------------------------ cart quote
async def quote_cart(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    items: list[Any],
    lang: str,
    *,
    channel: str | None = None,
    promo_code: str | None = None,
    user: User | None = None,
    storefront: Storefront | None = None,
) -> dict[str, Any]:
    """Server truth for a cart. Unavailable lines are flagged (not dropped) and excluded
    from the totals. Prices are the storefront's (base + markup); an optional promo code is
    evaluated read-only (no lock, no reservation): the result is shown, never trusted."""
    ts = await tenant_settings(db, tenant_id)
    require_feature(ts, "cart")
    pricer = await Pricer.load(db, storefront)
    ids = list({i.product_id for i in items})
    products = {
        p.id: p
        for p in await db.scalars(
            select(Product).where(Product.id.in_(ids), Product.tenant_id == tenant_id)
        )
        if pricer is None or not pricer.is_hidden(p.id)  # hidden on this storefront
    }
    stock = await product_stock(db, products.values())
    vrows = await variants_svc.variants_for(db, tenant_id, products.keys(), include_archived=True)
    vcards = await variants_svc.stocked_counts(
        db, tenant_id, [(p, vrows.get(p.id, [])) for p in products.values()]
    )
    lines: list[dict[str, Any]] = []
    avail: list[tuple[int, Product, int]] = []  # (line index, product, line subtotal)
    currency = "CNY"
    half_cache: dict[tuple[uuid.UUID, uuid.UUID | None], bool] = {}
    for it in items:
        p = products.get(it.product_id)
        if p is None:
            lines.append(
                {
                    "product_id": str(it.product_id),
                    "variant_id": str(it.variant_id) if it.variant_id else None,
                    "variant_name": None,
                    "title": "",
                    "cover": None,
                    "unit_price": "0.00",
                    "currency": currency,
                    "stock": None,
                    "available": False,
                    "unavailable_reason": "archived",
                    "max_qty": 0,
                    "needs_input": False,
                    "input_missing": False,
                    "qty": it.qty,
                    "line_subtotal": "0.00",
                    "discount_minor": 0,
                }
            )
            continue
        variant = None
        variant_reason = None
        try:
            variant = variants_svc.pick_variant(vrows.get(p.id, []), it.variant_id)
        except ApiError as exc:  # flagged, never dropped: the cart shows why it cannot be bought
            variant_reason = (
                "variant_required" if exc.code == "variant_required" else ("variant_unavailable")
            )
        if variant is not None:
            s = variants_svc.variant_stock(p, variant, vcards)
        else:
            s = (
                p.manual_stock
                if p.delivery_mode == "manual"
                else (stock.get(p.id) if p.delivery_mode in STOCKED_MODES else None)
            )
        max_qty = MAX_QTY if s is None else min(MAX_QTY, s)
        if p.delivery_mode == "upstream_direct" and not variant_reason:
            variant_reason = "direct_buy_now_only"  # needs the buyer's session: buy-now only
        if p.delivery_mode == "upstream_cdk" and not variant_reason:
            # a half-price CDK needs a passed check and is sold one unit per buy-now order
            # (issue #54 F5): flagged here so it never blocks the rest of the cart
            vid = variant.id if variant else None
            if (p.id, vid) not in half_cache:
                half_cache[(p.id, vid)] = (
                    await halfcheck.requirement(db, tenant_id, p.id, vid) is not None
                )
            if half_cache[(p.id, vid)]:
                variant_reason = "half_check_buy_now"
        if p.delivery_mode == "upstream_vcc" and not vcc_sales_enabled():
            variant_reason = "not_sellable"  # owner decision 2026-11-17
        if p.status != "active" or variant_reason:
            max_qty = 0
        reason = (
            "archived"
            if p.status == "archived"
            else "unpublished"
            if p.status != "active"
            else variant_reason
            if variant_reason
            else "out_of_stock"
            if it.qty > max_qty
            else None
        )
        available = reason is None
        needs = is_enabled(p.buyer_input) and bool(p.buyer_input.get("required", True))
        base = variant.price_minor if variant else p.price_minor
        unit = pricer.unit(p, base) if pricer else base
        line_sub = unit * it.qty
        if available:
            avail.append((len(lines), p, line_sub))
        currency = p.currency
        lines.append(
            {
                "product_id": str(p.id),
                "variant_id": str(variant.id) if variant else None,
                "variant_name": pick(variant.name_i18n, lang) if variant else None,
                "title": pick(p.title_i18n, lang),
                "cover": p.images[0] if p.images else None,
                "unit_price": fmt(unit),
                "currency": p.currency,
                "stock": s,
                "available": available,
                "unavailable_reason": reason,
                "max_qty": max_qty,
                "needs_input": needs,
                # extra: the request carried no value for a required input
                "input_missing": needs and not (it.buyer_input or "").strip(),
                "qty": it.qty,
                "line_subtotal": fmt(line_sub),
                "discount_minor": 0,
                "preorder": preorder_svc.public_view(p, lang),
                # ADR-063: the payment channels this item may be paid with (None = any enabled)
                "pay_channels": list(p.pay_channels) if p.pay_channels else None,
            }
        )
    # ADR-063: only channels every available line allows; none in common = check out separately
    allow = intersect(prod.pay_channels for _i, prod, _s in avail)
    cfg = channel_by_id(ts, channel, allow)
    fallback = bool(channel) and cfg.id != channel  # requested channel is off: flagged
    promo: dict[str, Any] | None = None
    alloc = [0] * len(avail)
    if promo_code and promo_code.strip():
        try:
            require_feature(ts, "promo_codes")
            if storefront is not None:
                raise PromoError("promo_not_applicable")
            if not avail:
                raise PromoError("promo_not_applicable")
            ev = await promo_svc.evaluate(
                db,
                tenant_id=tenant_id,
                user=user,
                code=promo_code,
                lines=[PromoLine(p.id, p.category, sub) for _i, p, sub in avail],
                currency=currency,
                lock=False,
            )
            alloc = ev.allocation
            promo = {"code": ev.promo.code, "discount_minor": ev.discount_minor}
        except ApiError as exc:
            # anonymous callers learn nothing about which codes exist / their limits
            promo = {
                "error": "promo_invalid"
                if user is None and exc.code.startswith("promo_")
                else exc.code
            }
    subtotal = fee = discount = 0
    for (idx, _p, sub), disc in zip(avail, alloc, strict=True):
        # MONEY: fee on the discounted line, exactly as create_checkout will charge it
        line_fee, _ = split_amount(sub, cfg.permille, disc, cfg.whole)
        subtotal += sub
        discount += disc
        fee += line_fee
        lines[idx]["discount_minor"] = disc
    return {
        "lines": lines,
        "subtotal": fmt(subtotal),
        "discount": fmt(discount),
        "discount_minor": discount,
        "fee": fmt(fee),
        "fee_rate": fee_rate(cfg.permille),
        "total": fmt(subtotal - discount + fee),
        "channel": cfg.id,
        "channel_fallback": fallback,
        # the lines have no payment method in common: the cart cannot be checked out as one
        "channel_conflict": allow is not None and not allow,
        # per enabled + allowed channel, per-line ceiling (identical to create_checkout)
        "channel_totals": channel_totals_view(
            totals_by_channel(
                ts, [(sub, d) for (_i, _p, sub), d in zip(avail, alloc, strict=True)], allow
            )
        ),
        "currency": currency,
        "promo": promo,
    }


# ------------------------------------------------------------------ views
async def checkout_views(db: AsyncSession, cos: list[Checkout]) -> list[dict[str, Any]]:
    if not cos:
        return []
    rows = list(
        await db.scalars(
            select(Order)
            .where(
                Order.checkout_id.in_([c.id for c in cos]),
                Order.tenant_id.in_({c.tenant_id for c in cos}),
            )
            .order_by(Order.created_at, Order.id)
        )
    )
    by: dict[uuid.UUID, list[Order]] = {}
    for o in rows:
        by.setdefault(o.checkout_id, []).append(o)  # type: ignore[arg-type]
    ts_cache = {
        t: await tenant_settings(db, t)
        for t in {c.tenant_id for c in cos if c.status == "pending_payment"}
    }
    # ADR-063: a pending checkout offers only the channels all its products allow
    pending = {c.id for c in cos if c.status == "pending_payment"}
    pids = {o.product_id for o in rows if o.product_id and o.checkout_id in pending}
    lists: dict[uuid.UUID, list[str] | None] = {}
    if pids:
        found = await db.execute(
            select(Product.id, Product.pay_channels).where(
                Product.id.in_(pids), Product.tenant_id.in_({c.tenant_id for c in cos})
            )
        )
        lists = dict(found.tuples().all())
    out = []
    for c in cos:
        os_ = by.get(c.id, [])
        out.append(
            {
                "checkout_no": c.checkout_no,
                "status": c.status,
                "amount": fmt(c.amount_minor),
                "currency": c.currency,
                "expires_at": iso(c.expires_at),
                "order_nos": [o.order_no for o in os_],
                "subtotal": fmt(sum(o.subtotal_minor for o in os_)),
                "discount": fmt(sum(o.discount_minor for o in os_)),
                "discount_minor": sum(o.discount_minor for o in os_),
                "fee": fmt(sum(o.fee_minor for o in os_)),
                "fee_rate": fee_rate(os_[0].fee_permille) if os_ else "0%",
                "channel": c.channel,
                "channel_totals": channel_totals_view(
                    totals_by_channel(
                        ts_cache[c.tenant_id],
                        [(o.subtotal_minor, o.discount_minor) for o in os_],
                        intersect(lists.get(o.product_id) for o in os_ if o.product_id),
                    )
                )
                if c.status == "pending_payment" and os_
                else None,
                "paid_at": iso(c.paid_at),
                "created_at": iso(c.created_at),
            }
        )
    return out


async def get_owned_checkout(
    db: AsyncSession, checkout_no: str, user: User, *, lock: bool = False
) -> Checkout:
    stmt = select(Checkout).where(
        Checkout.checkout_no == checkout_no.upper()[:16], Checkout.tenant_id == user.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update()
    co = await db.scalar(stmt)
    if co is None or co.buyer_id != user.id:
        raise NotFound("Checkout not found")
    return co


# ------------------------------------------------------------------ create
async def create_checkout(
    db: AsyncSession,
    settings: Settings,
    buyer: User,
    items: list[Any],
    source: str | None,
    ip: str | None,
    lang: str,
    *,
    channel: str | None = None,
    promo_code: str | None = None,
    storefront: Storefront | None = None,
    preorder_ack: bool = False,
) -> dict[str, Any]:
    if not 1 <= len(items) <= MAX_LINES:
        raise Validation(f"a checkout has 1 to {MAX_LINES} lines")
    ts = await tenant_settings(db, buyer.tenant_id)
    require_feature(ts, "cart")
    await enforce_payables_cap(db, settings, buyer)  # buyer row lock BEFORE the promo row lock
    pricer = await Pricer.load(db, storefront)
    ids = list({i.product_id for i in items})
    products = {
        p.id: p
        for p in await db.scalars(
            select(Product).where(
                Product.id.in_(ids),
                Product.tenant_id == buyer.tenant_id,
                Product.status == "active",
            )
        )
        if pricer is None or not pricer.is_hidden(p.id)
    }
    if len(products) != len(ids):
        raise NotFound("Product not found")
    for p in products.values():
        ensure_sellable(settings, p.delivery_mode)
    if len({p.currency for p in products.values()}) > 1:
        raise Validation("All items must use the same currency")
    # variants: a product with an active variant needs one per line (422), foreign ids are 404
    vrows = await variants_svc.variants_for(
        db, buyer.tenant_id, products.keys(), include_archived=True
    )
    chosen = [variants_svc.pick_variant(vrows.get(i.product_id, []), i.variant_id) for i in items]
    # stock: summed per product (variant-less lines) / per variant (no oversell via duplicates)
    want: dict[uuid.UUID, int] = {}
    want_v: dict[uuid.UUID, int] = {}
    for it, v in zip(items, chosen, strict=True):
        if v is None:
            want[it.product_id] = want.get(it.product_id, 0) + it.qty
        else:
            want_v[v.id] = want_v.get(v.id, 0) + it.qty
    # lock ALL goods product rows in id order BEFORE the promo row (global order: buyer ->
    # products sorted -> promo): carts, buy-nows and quotes never deadlock each other
    goods_ids = sorted(
        pid
        for pid in {i.product_id for i in items}
        if products[pid].delivery_mode in ("manual", "auto_card")
    )
    await lock_manual_products(db, buyer.tenant_id, goods_ids)
    await variants_svc.lock_variants(db, buyer.tenant_id, want_v.keys())
    for v in {v.id: v for v in chosen if v is not None}.values():
        if products[v.product_id].delivery_mode == "auto_card":
            await require_auto_stock(db, buyer.tenant_id, v.product_id, want_v[v.id], v.id)
    for pid in (pid for pid in goods_ids if pid in want):
        p = products[pid]
        if p.delivery_mode == "auto_card":  # free cards minus reservations (row lock held)
            await require_auto_stock(db, buyer.tenant_id, pid, want[pid])
        else:
            await db.refresh(p, ["manual_stock"])
            if p.manual_stock is not None and p.manual_stock < want[pid]:
                raise OutOfStock("Not enough stock", extra={"product_id": str(pid)})
    # ADR-063: the channels every product of the cart allows (none in common: 422)
    allow = intersect(p.pay_channels for p in products.values())
    paychannels.require_common(allow)
    if channel:
        paychannels.require(channel, allow)
    cfg = channel_by_id(await tenant_settings(db, buyer.tenant_id), channel, allow)
    if channel and cfg.id != channel:
        raise ChannelUnavailable("Payment channel is not available")  # never a silent re-price
    if not cfg.enabled:
        raise Unavailable("Payment channel is not available")
    if any(products[i.product_id].delivery_mode == "upstream_sms" for i in items):
        raise Validation("Verification codes are bought on their own page", code="sms_buy_now_only")
    if any(products[i.product_id].delivery_mode == "upstream_direct" for i in items):
        raise Validation(
            "This product is bought on its own page (it needs your account session)",
            code="direct_buy_now_only",
        )
    inputs = [normalize_value(products[i.product_id].buyer_input, i.buyer_input) for i in items]
    # MONEY: unit price = variant/base + storefront markup (server side); one order per line.
    bases = [
        v.price_minor if v is not None else products[i.product_id].price_minor
        for i, v in zip(items, chosen, strict=True)
    ]
    units = [
        pricer.unit(products[i.product_id], b) if pricer else b
        for i, b in zip(items, bases, strict=True)
    ]
    markups = [
        pricer.markup(products[i.product_id], b) * i.qty if pricer else 0
        for i, b in zip(items, bases, strict=True)
    ]
    subs = [u * i.qty for u, i in zip(units, items, strict=True)]
    currency = next(iter(products.values())).currency
    ev = None
    discounts = [0] * len(items)
    if promo_code and promo_code.strip():
        require_feature(ts, "promo_codes")
        if storefront is not None:  # v5: no promo on reseller storefronts
            raise PromoError("promo_not_applicable")
        ev = await promo_svc.evaluate(
            db,
            tenant_id=buyer.tenant_id,
            user=buyer,
            code=promo_code,
            lines=[
                PromoLine(products[i.product_id].id, products[i.product_id].category, sub)
                for i, sub in zip(items, subs, strict=True)
            ],
            currency=currency,
            lock=True,  # promo row FOR UPDATE until commit
        )
        discounts = ev.allocation  # sums to ev.discount_minor, each < its line subtotal
    # fee per order on (subtotal - discount); the checkout amount is the sum of the orders
    total = sum(
        split_amount(sub, cfg.permille, disc, cfg.whole)[1]
        for sub, disc in zip(subs, discounts, strict=True)
    )
    ttl = (await tenant_order_limits(db, settings, buyer.tenant_id))[1]
    expires_at = utcnow() + timedelta(minutes=ttl)
    co = Checkout(
        tenant_id=buyer.tenant_id,
        checkout_no=new_checkout_no(),
        buyer_id=buyer.id,
        amount_minor=total,
        currency=currency,
        status="pending_payment",
        expires_at=expires_at,
        reseller_id=storefront.id if storefront else None,
        promo_code_id=ev.promo.id if ev else None,
    )
    db.add(co)
    await db.flush()
    conv_id = await chat.conversation_id_for_order(db, buyer)
    orders: list[Order] = []
    codes: dict[str, str] = {}
    for it, value, sub, disc, mk, variant in zip(
        items, inputs, subs, discounts, markups, chosen, strict=True
    ):
        p = products[it.product_id]
        order, _msg = await create_order(
            db,
            settings=settings,
            buyer=buyer,
            title=pick(p.title_i18n, buyer.locale),
            amount_minor=sub,
            discount_minor=disc,
            promo_code_id=ev.promo.id if ev else None,
            reseller_id=storefront.id if storefront else None,
            reseller_markup_minor=mk,
            currency=p.currency,
            qty=it.qty,
            delivery_mode=p.delivery_mode,
            product_id=p.id,
            quote_id=None,
            conversation_id=conv_id,
            ip=ip,
            source=source,
            buyer_input=value,
            fee_permille=cfg.permille,
            checkout_id=co.id,
            expires_at=expires_at,
            enforce_cap=False,
            variant=variant,
            preorder_ack=preorder_ack,
        )
        orders.append(order)
        codes[order.order_no] = order.access_code_plain  # type: ignore[attr-defined]
    if sum(o.amount_minor for o in orders) != co.amount_minor:
        raise InvalidState("Checkout amount does not match its orders")  # invariant: rolls back
    if ev is not None:
        if sum(o.discount_minor for o in orders) != ev.discount_minor:
            raise InvalidState("Promo allocation does not match")  # invariant: rolls back
        await promo_svc.reserve(db, ev, buyer, checkout_id=co.id, ip=ip)
    await audit(
        db,
        tenant_id=co.tenant_id,
        action="checkout.created",
        actor_id=buyer.id,
        actor_role=buyer.role,
        target=f"checkout:{co.id}",
        after={"status": co.status, "amount_minor": co.amount_minor},
        ip=ip,
        detail={
            "order_nos": [o.order_no for o in orders],
            "source": source,
            "discount_minor": sum(o.discount_minor for o in orders),
            "reseller_id": str(storefront.id) if storefront else None,
        },
    )
    await db.commit()
    (view,) = await checkout_views(db, [co])
    return {
        "checkout": view,
        "orders": await order_views(db, orders, owner_id=buyer.id, lang=lang),
        "access_codes": codes,
    }


# ------------------------------------------------------------------ pay
async def recompute_fees(
    db: AsyncSession,
    co: Checkout,
    orders: list[Order],
    permille: int,
    user: User,
    *,
    channel: str | None = None,
) -> None:
    """Re-apply the chosen channel's rate to every member and the checkout amount
    (caller holds the checkout + orders locks)."""

    def snap() -> dict[str, Any]:
        return {
            "amount_minor": co.amount_minor,
            "orders": [
                {
                    "id": str(o.id),
                    "fee_minor": o.fee_minor,
                    "fee_permille": o.fee_permille,
                    "amount_minor": o.amount_minor,
                    "version": o.version,
                }
                for o in orders
            ],
        }

    before = snap()
    whole = fee_whole(await tenant_settings(db, co.tenant_id))
    for o in orders:
        fee, total = split_amount(o.subtotal_minor, permille, o.discount_minor, whole)
        o.fee_minor, o.fee_permille, o.amount_minor = fee, permille, total
        o.version += 1
    co.amount_minor = sum(o.amount_minor for o in orders)
    await audit(
        db,
        tenant_id=co.tenant_id,
        action="checkout.fee_recomputed",
        actor_id=user.id,
        actor_role=user.role,
        target=f"checkout:{co.id}",
        before=before,
        after=snap(),
        detail={"fee_permille": permille, "channel": channel, "was_channel": co.channel},
    )


async def pay_checkout(
    db: AsyncSession,
    res: Resources,
    checkout_no: str,
    user: User,
    channel: str,
    ip: str | None = None,
    expected_binding: str | None = None,
) -> str:
    from app.modules.payments import gateways

    co = await get_owned_checkout(db, checkout_no, user, lock=True)
    orders = list(
        await db.scalars(
            select(Order)
            .where(Order.checkout_id == co.id, Order.tenant_id == co.tenant_id)
            .order_by(Order.id)
            .with_for_update()
        )
    )
    from app.modules.challenges.service import check_marker

    check_marker(co, orders, expected_binding)
    if co.status != "pending_payment" or any(o.status != "pending_payment" for o in orders):
        raise InvalidState("Checkout is not awaiting payment")
    if co.expires_at is not None and co.expires_at <= utcnow():
        raise InvalidState("Checkout has expired")
    for o in orders:  # no virtual card is paid for any more (owner decision 2026-11-17)
        ensure_sellable(res.settings, o.delivery_mode)
    usdt = is_usdt(channel)
    if usdt and not res.bepusdt.configured:
        raise Unavailable("Payment channel not configured")
    if not usdt and not await gateways.configured(db, res, user.tenant_id):
        raise Unavailable("Payment channel not configured")
    allow = await paychannels.for_products(db, co.tenant_id, [o.product_id for o in orders])
    permille = await check_channel(db, co.tenant_id, channel, allow)
    if await db.scalar(
        select(Payment.id).where(
            (Payment.checkout_id == co.id) | Payment.order_id.in_([o.id for o in orders])
        )
    ):
        raise InvalidState("A payment was already received for this checkout")
    old_minor = co.amount_minor
    old_by_order = {o.id: o.amount_minor for o in orders}
    if any(o.fee_permille != permille for o in orders):
        # a pay URL / USDT attempt for the old amount may be out: its notify will no longer match
        # co.amount_minor -> manual review (settle amount-mismatch path)
        await recompute_fees(db, co, orders, permille, user, channel=channel)
    msgs = []
    if co.amount_minor != old_minor:
        for o in orders:
            m = await post_system(
                db,
                tenant_id=o.tenant_id,
                conversation_id=o.conversation_id,
                event="price_changed",
                order_id=str(o.id),
                amount=fmt(o.amount_minor),
                old_amount=fmt(old_by_order[o.id]),
                currency=o.currency,
                version=o.version,
            )
            if m is not None:
                msgs.append((o, m))
    if co.channel is not None and co.channel != channel:
        if co.amount_minor == old_minor:  # fee unchanged: the switch itself is still audited
            await audit(
                db,
                tenant_id=co.tenant_id,
                action="checkout.channel_changed",
                actor_id=user.id,
                actor_role=user.role,
                target=f"checkout:{co.id}",
                before={"channel": co.channel},
                after={"channel": channel},
            )
        await usdt_svc.drop_attempt(res, co.checkout_no)
    co.channel = channel
    for o in orders:  # member orders show the chosen channel while payment is pending (v9 §3)
        o.channel = channel
    name = orders[0].title if len(orders) == 1 else f"{orders[0].title} +{len(orders) - 1}"
    if usdt:
        no, minor, cur = co.checkout_no, co.amount_minor, co.currency
        await db.commit()  # release the row locks before the gateway call
        await usdt_svc.start_attempt(
            res,
            no=no,
            title=name,
            amount_minor=minor,
            currency=cur,
            channel=channel,
            db=db,
            tid=co.tenant_id,
        )
        await _announce(res, db, msgs)
        return f"/pay/usdt/{no}"
    tid, no, minor, currency = co.tenant_id, co.checkout_no, co.amount_minor, co.currency
    await db.commit()
    prepared = await gateways.prepare(
        db, res, tid=tid, no=no, title=name, amount_minor=minor, currency=currency, ip=ip
    )
    if prepared:
        url = prepared
    else:
        # Evidence first, committed below before the URL is returned (issue #32).
        await gateways.record_legacy_url(db, tid, no)
        url = res.zpay.build_pay_url(no, name, to_decimal(minor))
    await db.commit()
    if not prepared:
        await gateways.ensure_still_payable(db, tid, no)
    await _announce(res, db, msgs)
    return url


async def _announce(res: Resources, db: AsyncSession, msgs: list[tuple[Order, Any]]) -> None:
    for o, m in msgs:
        await broadcast_order(res, db, o, [m])
