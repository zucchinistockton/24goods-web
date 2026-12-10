"""Staff-side order operations: price change, manual delivery, cancel, listing."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, insert, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.cardvault import CardContext
from app.core.config import Settings
from app.core.deps import Page
from app.core.errors import AlreadyPaid, Conflict, InvalidState, NotFound, OutOfStock, Validation
from app.core.money import MoneyError, fmt, parse_amount
from app.core.resources import Resources
from app.core.scoped import get_scoped
from app.core.settings_v5 import section
from app.models import (
    Attachment,
    AuditLog,
    CardStock,
    Checkout,
    Message,
    Order,
    OrderEvent,
    Outbox,
    Payment,
    PaymentAttempt,
    ProcurementJob,
    Product,
    ProductVariant,
    SmsSession,
    User,
)
from app.modules.aftersales import service as aftersales_svc
from app.modules.catalog.service import escape_like
from app.modules.catalog.variants import reserve_variant_stock
from app.modules.chat.messages import post_system
from app.modules.common.modes import UPSTREAM_MODES
from app.modules.common.sitedefaults import delivery_deadlines, order_terms
from app.modules.common.views import iso
from app.modules.content.site import tenant_settings
from app.modules.orders import cancel as cancel_svc
from app.modules.orders import halfcheck
from app.modules.orders.events import add_event, snapshot
from app.modules.orders.service import (
    available_stock,
    broadcast_order,
    lock_manual_products,
    order_views,
    release_manual_stock,
    reserve_manual_stock,
    reserved_auto_stock,
)
from app.modules.payments.channels import fee_whole, split_amount
from app.modules.payments.settle import (
    apply_sold,
    lock_checkout,
    payment_for_order,
    post_payment_ledger,
    sold_keys,
)
from app.modules.promo import service as promo_svc
from app.procurement.engine import close_order_jobs

# Attempts a buyer may still be paying: a staff price change while one is open lands a payment
# of the OLD price in manual_review (amount_changed), so the change asks for a confirmation.
OPEN_PAYMENT_STATES = ("preparing", "ready", "unknown")
# Holds of a supplier-sourced order that never became ``paid`` (so no procurement job or SMS
# session exists yet): releasing it emits exactly one ``order.paid`` into procurement.
UPSTREAM_RELEASABLE_HOLDS = ("late_payment", "amount_changed", "amount_mismatch")
# Holds for money that differs from the order (EPay / reconcile: amount_changed, BEpusdt:
# amount_mismatch); "accept the paid amount" may restore the price before a staff change.
PRICE_HOLDS = ("amount_changed", "amount_mismatch")
# An SMS session that can no longer hand out a code: staff may hand the order over by hand.
SMS_SESSION_DONE = ("failed",)


async def lock_order(db: AsyncSession, order_id: uuid.UUID, tenant_id: uuid.UUID) -> Order:
    order = await db.scalar(
        select(Order).where(Order.id == order_id, Order.tenant_id == tenant_id).with_for_update()
    )
    if order is None:
        raise NotFound("Order not found")
    return order


async def lock_for_release(db: AsyncSession, order_id: uuid.UUID, tenant_id: uuid.UUID) -> Order:
    """Lock an order that may leave ``manual_review``: a checkout member takes the checkout lock
    first (checkout -> orders by id, the order every settlement path uses), so updating the
    checkout's own status afterwards cannot invert the lock order."""
    co_id = await db.scalar(
        select(Order.checkout_id).where(Order.id == order_id, Order.tenant_id == tenant_id)
    )
    if co_id is not None:
        await lock_checkout(db, co_id, tenant_id)
    return await lock_order(db, order_id, tenant_id)


async def _checkout_left_review(
    db: AsyncSession, order: Order, agent: User, ip: str | None
) -> None:
    """#72 audit L1: once no member of a held checkout is still held, the checkout is paid
    (caller holds the checkout lock via ``lock_for_release``)."""
    if order.checkout_id is None:
        return
    co = await db.scalar(
        select(Checkout).where(
            Checkout.id == order.checkout_id, Checkout.tenant_id == order.tenant_id
        )
    )
    if co is None or co.status != "manual_review":
        return
    held = await db.scalar(
        select(func.count(Order.id)).where(
            Order.checkout_id == co.id,
            Order.tenant_id == co.tenant_id,
            Order.status == "manual_review",
        )
    )
    if held:
        return
    co.status = "paid"
    await audit(
        db,
        tenant_id=co.tenant_id,
        action="checkout.hold_released",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"checkout:{co.id}",
        before={"status": "manual_review"},
        after={"status": "paid"},
        ip=ip,
    )


async def _sale_counted(db: AsyncSession, order: Order) -> bool:
    """A sale is counted (``products.sold``) exactly when the order once entered ``paid``."""
    return (
        await db.scalar(
            select(func.count(OrderEvent.id)).where(
                OrderEvent.order_id == order.id,
                OrderEvent.tenant_id == order.tenant_id,
                OrderEvent.to_status == "paid",
            )
        )
        or 0
    ) > 0


async def change_price(
    db: AsyncSession,
    order_id: uuid.UUID,
    amount: str,
    reason: str,
    agent: User,
    ip: str | None,
    remove_markup: bool = False,
    confirm_open_payment: bool = False,
) -> tuple[Order, Message | None]:
    try:
        new_minor = parse_amount(amount)
    except MoneyError as exc:
        raise Validation(f"amount: {exc}") from None
    order = await lock_order(db, order_id, agent.tenant_id)
    if order.status != "pending_payment":
        raise InvalidState("Price can only change while awaiting payment")
    if order.checkout_id is not None:
        raise InvalidState(
            "This order is part of a cart checkout; close the checkout instead",
            code="reprice_checkout_member",
        )
    if order.kind != "goods":
        raise InvalidState("This order's price cannot be changed", code="reprice_not_goods")
    floor_total = 0
    if order.product_id is not None:
        product = await get_scoped(db, Product, order.product_id, order.tenant_id)
        if product is None:  # floor unknown: never reprice blind
            raise InvalidState("The order's product no longer exists", code="reprice_not_goods")
        floor_unit = product.floor_price_minor
        if order.variant_id is not None:  # a variant order's floor is the variant's
            variant = await get_scoped(db, ProductVariant, order.variant_id, order.tenant_id)
            if variant is None:
                raise InvalidState("The order's variant no longer exists", code="reprice_not_goods")
            floor_unit = variant.floor_price_minor
        floor_total = floor_unit * order.qty
        if new_minor < floor_total:
            raise Validation("amount is below the floor price", code="reprice_below_floor")
    # read BEFORE the order is touched: a query autoflushes, and a half-updated row breaks the
    # amount CHECK (subtotal - discount + fee)
    whole = fee_whole(await tenant_settings(db, order.tenant_id))
    # issue #131 (production 2026-12-03): repriced 16 s after the QR was issued, the buyer paid
    # the OLD amount 16 s later and the order was held (amount_changed). Staff confirm first.
    now = datetime.now(timezone.utc)
    open_payment = bool(
        await db.scalar(
            select(func.count())
            .select_from(PaymentAttempt)
            .where(
                PaymentAttempt.tenant_id == order.tenant_id,
                PaymentAttempt.local_ref == order.order_no,
                PaymentAttempt.status.in_(OPEN_PAYMENT_STATES),
                or_(PaymentAttempt.expires_at.is_(None), PaymentAttempt.expires_at > now),
            )
        )
    )
    if open_payment and not confirm_open_payment:
        raise Conflict(
            "The buyer has an open payment for the current price", code="reprice_open_payment"
        )
    before = snapshot(order)
    old_discount, old_markup = order.discount_minor, order.reseller_markup_minor
    old_subtotal, old_fee = order.subtotal_minor, order.fee_minor
    if order.promo_code_id is not None or old_discount > 0:
        # the staff price replaces the promo: reserved -> released (-used_count)
        await promo_svc.release(db, order_id=order.id, tenant_id=order.tenant_id, expect=True)
        order.discount_minor = 0
        order.promo_code_id = None
    # reseller markup is a slice of the subtotal on top of the merchant's base price (as quoted
    # at order time): a staff discount comes out of the markup first, the merchant's base last
    base_total = order.subtotal_minor - old_markup
    order.reseller_markup_minor = (
        0 if remove_markup else max(0, min(old_markup, new_minor - base_total))
    )
    old_minor = order.amount_minor
    # staff set the new SUBTOTAL; the channel fee is recomputed at the rate the order carries
    fee, total = split_amount(new_minor, order.fee_permille, 0, whole)  # no discount after it
    order.subtotal_minor = new_minor
    order.fee_minor = fee
    order.amount_minor = total
    order.version += 1
    order.channel = None  # previously issued pay URLs no longer match (-> manual_review)
    await add_event(
        db,
        order,
        order.status,
        order.status,
        actor_id=agent.id,
        reason=f"price_changed {fmt(old_minor)} -> {fmt(total)}: {reason}"[:500],
    )
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.price_changed",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        ip=ip,
        detail={
            "reason": reason,
            "old_discount_minor": old_discount,
            "new_discount_minor": order.discount_minor,
            "old_markup_minor": old_markup,
            "new_markup_minor": order.reseller_markup_minor,
            "remove_markup": remove_markup,
            # the exact old parts: "accept the paid amount" restores them (_revert_to_paid_price)
            "old_subtotal_minor": old_subtotal,
            "old_fee_minor": old_fee,
            "open_payment": open_payment,
        },
    )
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
    await db.commit()
    return order, msg


async def deliver_manual(
    db: AsyncSession,
    order_id: uuid.UUID,
    text: str,
    attachment_id: uuid.UUID | None,
    agent: User,
    ip: str | None,
) -> tuple[Order, Message | None]:
    order = await lock_order(db, order_id, agent.tenant_id)
    if order.delivery_mode != "manual" or order.status != "paid":
        raise InvalidState("Only paid manual orders can be delivered")
    if attachment_id is not None:
        att = await get_scoped(db, Attachment, attachment_id, agent.tenant_id)
        # Only a file the acting staff member uploaded: never a buyer's private chat upload
        # (that would hand it to another buyer through the order), not even for admins.
        if att is None or att.owner_id != agent.id or att.purpose not in ("chat", "delivery"):
            raise NotFound("Attachment not found")
        att.purpose = "delivery"
    before = snapshot(order)
    now = datetime.now(timezone.utc)
    product = (
        await get_scoped(db, Product, order.product_id, order.tenant_id)
        if order.product_id
        else None
    )
    t_hours, t_months = order_terms(order, product)
    until, confirm_at = delivery_deadlines(
        now,
        mode=order.delivery_mode,
        product_hours=t_hours,
        product_months=t_months,
        tenant_settings=await tenant_settings(db, order.tenant_id),
    )
    order.status = "delivered"
    order.delivered_at = now
    order.after_sales_until = until
    order.auto_confirm_at = confirm_at
    order.manual_delivery_text = text.strip()
    order.manual_delivery_attachment_id = attachment_id
    order.version += 1
    await add_event(db, order, "paid", "delivered", actor_id=agent.id, reason="manual_delivery")
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.delivered",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        ip=ip,
        detail={"mode": "manual"},
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="delivered",
        order_id=str(order.id),
        delivered_at=iso(order.delivered_at),
    )
    await db.commit()
    return order, msg


async def requeue_delivery(
    db: AsyncSession,
    order_id: uuid.UUID,
    agent: User,
    ip: str | None,
    reason: str | None = None,
) -> tuple[Order, Message | None]:
    """v8 A.2: put a held (out-of-stock) auto-card order back on the delivery queue once cards
    exist again. Never infers payment from the status: a succeeded payment covering the
    order and its booked ledger entry are re-checked here; the delivery worker then runs the
    normal path (it locks the order and re-claims cards)."""
    order = await lock_for_release(db, order_id, agent.tenant_id)
    if order.kind != "goods" or order.delivery_mode != "auto_card":
        raise InvalidState("Only auto-delivery goods orders can be requeued")
    if order.status != "manual_review":
        raise InvalidState("Only an order held for review can be requeued")
    pay = await payment_for_order(db, order)
    if (
        pay is None
        or pay.status != "succeeded"
        or pay.currency != order.currency
        or pay.amount_minor < order.amount_minor
        or order.paid_at is None
        or not await aftersales_svc._has_open_ledger(db, order)
    ):
        raise InvalidState("A verified payment covering this order is required")
    if order.product_id is None:
        raise InvalidState("The order has no product to deliver")
    await lock_manual_products(db, order.tenant_id, [order.product_id])
    free = await available_stock(
        db, order.product_id, order.variant_id
    ) - await reserved_auto_stock(db, order.tenant_id, order.product_id, order.variant_id)
    if free < order.qty:
        raise OutOfStock("Not enough stock to deliver this order yet")
    before = snapshot(order)
    order.status = "paid"
    order.version += 1
    await add_event(
        db, order, "manual_review", "paid", actor_id=agent.id, reason="delivery_requeued"
    )
    await _checkout_left_review(db, order, agent, ip)
    db.add(
        Outbox(
            tenant_id=order.tenant_id,
            topic="order.paid",
            key=f"{order.id}:requeue:{order.version}",  # one event per requeue, never twice
            payload={"order_id": str(order.id), "tenant_id": str(order.tenant_id)},
        )
    )
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.delivery_requeued",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        ip=ip,
        detail={"payment_id": str(pay.id), "reason": reason},
        severity="warning",
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="delivery_requeued",
        order_id=str(order.id),
    )
    await db.commit()
    return order, msg


HOLD_OUTCOMES = ("accept", "close", "deliver")


async def hold_reason(db: AsyncSession, order: Order) -> tuple[str | None, str | None]:
    """Reason and actor kind of the latest transition into ``manual_review``."""
    ev = await db.scalar(
        select(OrderEvent)
        .where(
            OrderEvent.order_id == order.id,
            OrderEvent.tenant_id == order.tenant_id,
            OrderEvent.to_status == "manual_review",
        )
        .order_by(OrderEvent.id.desc())
        .limit(1)
    )
    return (ev.reason, ev.actor_kind) if ev is not None else (None, None)


async def _verified_payment(db: AsyncSession, order: Order) -> Payment:
    """Same evidence rule as ``requeue_delivery``: never infer payment from the status."""
    pay = await payment_for_order(db, order)
    if (
        pay is not None
        and pay.status == "succeeded"
        and pay.currency == order.currency
        and pay.amount_minor < order.amount_minor
    ):
        # paid less than the order says (a QR of the price before a staff change): the console
        # offers "accept the paid amount" (restore that price) or a refund (issue #131)
        raise InvalidState("The payment is below the order amount", code="payment_below_amount")
    if (
        pay is None
        or pay.status != "succeeded"
        or pay.currency != order.currency
        or pay.amount_minor < order.amount_minor
        or not await aftersales_svc._has_open_ledger(db, order)
    ):
        raise InvalidState("A verified payment covering this order is required")
    if order.paid_at is None:  # recorded after the hold (settle._record_unrecorded_payment)
        order.paid_at = pay.created_at
    return pay


async def release_hold(
    db: AsyncSession,
    res: Resources,
    order_id: uuid.UUID,
    outcome: str,
    reason: str,
    agent: User,
    ip: str | None,
    *,
    text: str | None = None,
    accept_paid_amount: bool = False,
) -> tuple[Order, Message | None]:
    """#72 B2: the exit from ``manual_review``.

    - ``accept``: a verified payment covers the order -> auto-card goes back on the delivery
      queue (``requeue_delivery``), anything else becomes ``paid`` (manual stock re-reserved
      under the product lock, refused if none is left) so staff can deliver it.
    - ``deliver`` (issue #131): a held SMS-code order whose session failed is handed over by
      hand: the code staff got themselves (``text``) is sealed into ``card_stock`` and leaves
      through ``procure.fulfilled`` like an automatic one (the worker delivers it).
    - ``close``: only when NO payment is recorded for the payable AND a fresh gateway re-query
      of every attempt says unpaid / not found (anything unresolved -> 503, a paid answer is
      settled and the close refused) -> ``cancelled``, stock and promo released. A checkout
      closes as a whole, like a cancel.

    ``accept_paid_amount`` (accept, issue #131): an ``amount_changed`` hold whose payment equals
    the price before the last staff change gets that exact price back first.
    """
    clean = (reason or "").strip()
    if not clean:
        raise Validation("A reason is required")
    clean = clean[:200]
    if outcome == "accept":
        return await _accept_held(db, res.settings, order_id, clean, agent, ip, accept_paid_amount)
    if outcome == "deliver":
        return await _deliver_held(db, res, order_id, clean, text, agent, ip)
    if outcome == "close":
        return await _close_held(db, res, order_id, clean, agent, ip)
    raise Validation("Unknown outcome")


async def _sms_session_state(db: AsyncSession, order: Order) -> str | None:
    return await db.scalar(
        select(SmsSession.state).where(
            SmsSession.tenant_id == order.tenant_id, SmsSession.order_id == order.id
        )
    )


async def _revert_to_paid_price(
    db: AsyncSession, settings: Settings, order: Order, agent: User, ip: str | None
) -> None:
    """Issue #131: the buyer paid the QR of the price BEFORE the last staff change. Restore that
    exact price (subtotal, fee, markup as recorded by ``change_price``) so the recorded payment
    covers the order, then book the payment ledger that settle skipped for the mismatched
    amount. Refused unless the payment equals that old total; a promo discount that the change
    released, or a change recorded before the parts were kept, means a refund."""
    pay = await payment_for_order(db, order)
    if (
        pay is not None
        and pay.status == "succeeded"
        and pay.currency == order.currency
        and pay.amount_minor == order.amount_minor
    ):
        return  # the payment already matches the order: nothing to restore
    ev = await db.scalar(
        select(AuditLog)
        .where(
            AuditLog.tenant_id == order.tenant_id,
            AuditLog.action == "order.price_changed",
            AuditLog.target == f"order:{order.id}",
        )
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    old_total = (ev.before or {}).get("amount_minor") if ev is not None else None
    if (
        pay is None
        or pay.status != "succeeded"
        or pay.checkout_id is not None  # a cart payment covers several orders: never per order
        or pay.currency != order.currency
        or old_total is None
        or pay.amount_minor != old_total
    ):
        raise InvalidState(
            "The payment does not match the price before the last change",
            code="revert_amount_mismatch",
        )
    d = (ev.detail or {}) if ev is not None else {}
    sub, fee = d.get("old_subtotal_minor"), d.get("old_fee_minor")
    discount, markup = int(d.get("old_discount_minor") or 0), int(d.get("old_markup_minor") or 0)
    if discount > 0:
        raise InvalidState("The old price used a promo code; refund instead", code="revert_promo")
    if not isinstance(sub, int) or not isinstance(fee, int) or sub + fee != old_total:
        raise InvalidState(
            "The price before the change is not known exactly; refund instead",
            code="revert_parts_unknown",
        )
    before = snapshot(order)
    order.subtotal_minor = sub
    order.fee_minor = fee
    order.discount_minor = 0
    order.reseller_markup_minor = min(markup, sub)
    order.amount_minor = old_total
    order.version += 1
    await add_event(
        db,
        order,
        order.status,
        order.status,
        actor_id=agent.id,
        reason=f"price_reverted {fmt(before['amount_minor'])} -> {fmt(old_total)}: paid before"
        " the change",
    )
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.price_reverted",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        ip=ip,
        detail={"price_change_audit_id": ev.id if ev else None, "paid_minor": pay.amount_minor},
        severity="warning",
    )
    if not await aftersales_svc._has_open_ledger(db, order):
        # settle records a mismatched payment WITHOUT ledger lines; now the amounts agree
        await post_payment_ledger(db, settings, order, pay.channel)


async def _accept_held(
    db: AsyncSession,
    settings: Settings,
    order_id: uuid.UUID,
    reason: str,
    agent: User,
    ip: str | None,
    accept_paid_amount: bool = False,
) -> tuple[Order, Message | None]:
    order = await lock_for_release(db, order_id, agent.tenant_id)
    if order.status != "manual_review":
        raise InvalidState("Only an order held for review can be released")
    if order.kind == "reseller_signup":
        raise InvalidState("A held sign-up order cannot be released here; refund it instead")
    held, _by = await hold_reason(db, order)
    if order.delivery_mode in UPSTREAM_MODES:
        # an order that already has procurement jobs is decided there (retry / switch source /
        # fulfil manually, review-v12). An order held BEFORE it ever became paid (its payment
        # arrived late, L3 of the M2 payment audit / issue #54 F4, or it paid a price that a
        # staff change replaced, issue #131) has no job and no SMS session yet: staff release
        # it into procurement below, which emits exactly one ``order.paid`` (the order row is
        # locked, the status moves once, procurement acts only on a ``paid`` order).
        jobs = await db.scalar(
            select(func.count())
            .select_from(ProcurementJob)
            .where(ProcurementJob.tenant_id == order.tenant_id, ProcurementJob.order_id == order.id)
        )
        sms_started = (
            order.delivery_mode == "upstream_sms"
            and await _sms_session_state(db, order) is not None
        )
        if held not in UPSTREAM_RELEASABLE_HOLDS or int(jobs or 0) > 0 or sms_started:
            if order.delivery_mode == "upstream_sms":
                # no procurement job behind an SMS order: hand it over by hand or refund it
                raise InvalidState(
                    "Hand this SMS order over by hand or refund it",
                    code="sms_hold_deliver_or_refund",
                )
            raise InvalidState(
                "Release supplier-sourced orders through their procurement jobs",
                code="use_procurement_actions",
            )
        # a half-price plan still needs its usable check (the engine refuses one without it); a
        # direct order whose session was swept while it was expired waits for the buyer's new
        # session in procurement (``credential_missing``) and nothing is bought without it
        await halfcheck.order_gate(db, order)
    if accept_paid_amount and held in PRICE_HOLDS:
        await _revert_to_paid_price(db, settings, order, agent, ip)
    pay = await _verified_payment(db, order)
    # #72 audit M3: count the sale from state (never entered ``paid`` before), for every mode
    count_sale = order.product_id is not None and not await _sale_counted(db, order)
    if order.kind == "goods" and order.delivery_mode == "auto_card":
        if count_sale:
            assert order.product_id is not None
            await apply_sold(db, {k: order.qty for k in sold_keys(order)})
        return await requeue_delivery(db, order_id, agent, ip, reason=reason)
    held_reason = held
    before = snapshot(order)
    if (
        order.kind == "goods"
        and order.delivery_mode == "manual"
        and order.product_id is not None
        and order.stock_reserved == 0
    ):
        # released when the order expired before the (late) payment arrived
        if order.variant_id is not None:
            order.stock_reserved = await reserve_variant_stock(
                db, order.tenant_id, order.variant_id, order.qty
            )
        else:
            order.stock_reserved = await reserve_manual_stock(
                db, order.tenant_id, order.product_id, order.qty
            )
    if count_sale:
        assert order.product_id is not None
        await apply_sold(db, {k: order.qty for k in sold_keys(order)})
    order.status = "paid"
    order.version += 1
    await add_event(
        db, order, "manual_review", "paid", actor_id=agent.id, reason=f"hold_accepted: {reason}"
    )
    await _checkout_left_review(db, order, agent, ip)
    db.add(
        Outbox(
            tenant_id=order.tenant_id,
            topic="order.paid",
            key=f"{order.id}:release:{order.version}",
            payload={"order_id": str(order.id), "tenant_id": str(order.tenant_id)},
        )
    )
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="order.hold_released",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        ip=ip,
        detail={
            "outcome": "accept",
            "reason": reason,
            "hold_reason": held_reason,
            "payment_id": str(pay.id),
            # #72 audit L2: an overpayment is visible in the trail (the surplus is refunded by hand)
            "paid_minor": pay.amount_minor,
            "order_minor": order.amount_minor,
            "overpaid": pay.amount_minor > order.amount_minor and pay.checkout_id is None,
        },
        severity="warning",
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="paid",
        text=(
            "Payment confirmed. An agent will deliver your order shortly."
            if order.delivery_mode == "manual"
            else None
        ),
        order_id=str(order.id),
        awaiting_delivery=order.delivery_mode == "manual",
    )
    await db.commit()
    return order, msg


async def _deliver_held(
    db: AsyncSession,
    res: Resources,
    order_id: uuid.UUID,
    reason: str,
    text: str | None,
    agent: User,
    ip: str | None,
) -> tuple[Order, Message | None]:
    """Issue #131 / ADR-057: an SMS-code order held because its session failed (no code
    arrived) is handed over by hand instead of refunded. The code is sealed with the vault
    PUBLIC key into ``card_stock`` as sold to the order (never stored, logged or audited in
    clear, AGENTS §1.1) and ``procure.fulfilled`` lets the delivery worker deliver it from the
    hold, exactly as it does for a late automatic code. The order is never ``paid`` meanwhile,
    so the buyer cannot start a second number."""
    code = (text or "").strip()
    if not (4 <= len(code) <= 256) or not code.isprintable():
        raise Validation("That is not a valid code", code="bad_code")
    order = await lock_for_release(db, order_id, agent.tenant_id)
    if order.status != "manual_review":
        raise InvalidState("Only an order held for review can be released")
    if order.kind != "goods" or order.delivery_mode != "upstream_sms" or order.product_id is None:
        raise InvalidState("Only a held SMS-code order is handed over here", code="deliver_not_sms")
    held, _by = await hold_reason(db, order)
    if held != "procurement_failed" or await _sms_session_state(db, order) not in SMS_SESSION_DONE:
        raise InvalidState(
            "Only an SMS order whose session failed is handed over by hand",
            code="sms_session_open",
        )
    pay = await _verified_payment(db, order)
    pending = await db.scalar(
        select(func.count(CardStock.id)).where(
            CardStock.tenant_id == order.tenant_id,
            CardStock.order_id == order.id,
            CardStock.status == "sold",
        )
    )
    if pending:  # a code is already bound to this order (handed over, the worker is on it)
        raise Conflict("This order already has its code", code="already_fulfilled")
    sealer = res.sealer
    card_id = uuid.uuid4()
    tid = str(order.tenant_id)
    values = {
        "id": card_id,
        "tenant_id": order.tenant_id,
        "product_id": order.product_id,
        "variant_id": order.variant_id,
        "blob": sealer.seal(code, CardContext(tid, str(order.product_id), str(card_id))),
        # like the engine's SMS code: never derived from the code (6 digits are brute-forceable)
        "fingerprint": sealer.card_fingerprint(tid, f"sms:manual:{order.id}"),
        "lookup_fp": None,
        "kid": sealer.active_kid,
        "status": "sold",
        "order_id": order.id,
        "created_by": agent.id,
    }
    del code
    try:
        async with db.begin_nested():
            await db.execute(insert(CardStock.__table__).values(**values))
    except IntegrityError:
        raise Conflict("This order already has its code", code="already_fulfilled") from None
    finally:
        values.clear()
    db.add(
        Outbox(
            tenant_id=order.tenant_id,
            topic="procure.fulfilled",
            key=f"fulfilled:{order.id}:sms:hand",
            payload={"order_id": str(order.id), "card_stock_ids": [str(card_id)]},
        )
    )
    await audit(  # who handed over a code, never the code
        db,
        tenant_id=order.tenant_id,
        action="order.hold_released",
        actor_id=agent.id,
        actor_role=agent.role,
        target=f"order:{order.id}",
        before=snapshot(order),
        after=snapshot(order),  # the worker moves it to delivered
        ip=ip,
        detail={
            "outcome": "deliver",
            "reason": reason,
            "hold_reason": held,
            "payment_id": str(pay.id),
            "card_stock_id": str(card_id),
        },
        severity="warning",
    )
    await db.commit()
    return order, None


def _hold_actions(
    order: Order, reason: str | None, pay: Payment | None, has_job: bool, sms_state: str | None
) -> list[str]:
    """Which ``release_hold`` outcomes apply to a held order (mirrors the checks above): close
    only without a recorded payment, accept / deliver only with one."""
    if order.kind == "reseller_signup":
        return []
    if pay is None:
        return ["close"]
    if order.delivery_mode not in UPSTREAM_MODES:
        return ["accept"]
    if has_job:
        return []  # released through the procurement job
    if order.delivery_mode == "upstream_sms" and sms_state is not None:
        ok = reason == "procurement_failed" and sms_state in SMS_SESSION_DONE
        return ["deliver"] if ok else []
    return ["accept"] if reason in UPSTREAM_RELEASABLE_HOLDS else []


async def _group_has_payment(db: AsyncSession, co: Checkout | None, orders: list[Order]) -> bool:
    cond = Payment.order_id.in_([o.id for o in orders])
    if co is not None:
        cond = or_(cond, Payment.checkout_id == co.id)
    return (
        await db.scalar(
            select(func.count(Payment.id)).where(Payment.tenant_id == orders[0].tenant_id, cond)
        )
        or 0
    ) > 0


async def _close_held(
    db: AsyncSession,
    res: Resources,
    order_id: uuid.UUID,
    reason: str,
    agent: User,
    ip: str | None,
) -> tuple[Order, Message | None]:
    from app.modules.payments.reconcile import emit_outcome

    actor_id, actor_role, tid = agent.id, agent.role, agent.tenant_id

    async def load() -> tuple[Checkout | None, list[Order]]:
        co, orders = await cancel_svc._load_group(db, tid, order_id, None)
        if (co is not None and co.status != "manual_review") or any(
            o.status != "manual_review" for o in orders
        ):
            raise InvalidState("Only an order held for review can be closed here")
        if await _group_has_payment(db, co, orders):
            raise InvalidState(
                "A payment is recorded for this order; accept it or refund it instead"
            )
        return co, orders

    co, orders = await load()
    no = co.checkout_no if co is not None else orders[0].order_no
    amount = co.amount_minor if co is not None else orders[0].amount_minor
    channel = co.channel if co is not None else orders[0].channel
    co_id = co.id if co is not None else None
    single_id = orders[0].id if co is None else None
    await db.rollback()  # never hold row locks across the gateway re-query
    found = await cancel_svc._settle_if_paid(db, res, co_id, single_id, no, amount, channel)
    if found is not None:
        await emit_outcome(res, db, found)
        raise AlreadyPaid("The gateway reports this order as paid; accept the payment instead")
    co, orders = await load()  # re-check under the locks: nothing may have landed meanwhile
    msgs: list[Message | None] = []
    held = {o.id: (await hold_reason(db, o))[0] for o in orders}
    for o in orders:
        before = snapshot(o)
        await close_order_jobs(
            db, o, actor_id=actor_id, actor_role=actor_role, ip=ip, reason="order_closed"
        )  # an upstream order held for review: its open jobs end with it
        o.status = "cancelled"
        o.cancel_reason = reason
        o.version += 1
        await add_event(
            db, o, "manual_review", "cancelled", actor_id=actor_id, reason=f"hold_closed: {reason}"
        )
        await audit(
            db,
            tenant_id=tid,
            action="order.hold_released",
            actor_id=actor_id,
            actor_role=actor_role,
            target=f"order:{o.id}",
            before=before,
            after=snapshot(o),
            ip=ip,
            detail={"outcome": "close", "reason": reason, "hold_reason": held[o.id]},
            severity="warning",
        )
        msgs.append(
            await post_system(
                db,
                tenant_id=tid,
                conversation_id=o.conversation_id,
                event="order_cancelled",
                text=f"Order closed by support: {reason}",
                order_id=str(o.id),
                reason=reason,
                by="staff",
            )
        )
    await release_manual_stock(db, tid, orders)
    if co is not None:
        await promo_svc.release(
            db, checkout_id=co.id, tenant_id=tid, expect=co.promo_code_id is not None
        )
        co.status = "cancelled"
        await audit(
            db,
            tenant_id=tid,
            action="checkout.hold_closed",
            actor_id=actor_id,
            actor_role=actor_role,
            target=f"checkout:{co.id}",
            before={"status": "manual_review"},
            after={"status": "cancelled"},
            ip=ip,
            detail={"reason": reason, "orders": len(orders)},
        )
    else:
        await promo_svc.release(
            db, order_id=orders[0].id, tenant_id=tid, expect=orders[0].promo_code_id is not None
        )
    await db.commit()
    for o, m in zip(orders, msgs, strict=True):
        await broadcast_order(res, db, o, [m])
    target = next(o for o in orders if o.id == order_id)
    msg = next(m for o, m in zip(orders, msgs, strict=True) if o.id == order_id)
    return target, msg


async def refund_undelivered(
    db: AsyncSession,
    order_id: uuid.UUID,
    reference: str,
    note: str | None,
    agent: User,
    ip: str | None,
    ack_irreversible: bool = False,
) -> tuple[Order, Message | None]:
    """v8 A.3: refund a paid-but-undelivered goods order (admin only, see the router). Same
    routine and reference rule as after-sales refunds."""
    ref = aftersales_svc.clean_reference(reference)
    order = await lock_order(db, order_id, agent.tenant_id)
    if order.kind != "goods" or order.status not in aftersales_svc.UNDELIVERED:
        raise InvalidState("Only a paid, undelivered order can be refunded here")
    await aftersales_svc.refund_order(
        db, order, agent, ip, ref, note, source="admin", ack_irreversible=ack_irreversible
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="order_refunded",
        order_id=str(order.id),
        reference=ref,
        note=(note or "").strip() or None,
    )
    await db.commit()
    return order, msg


async def cancel(
    db: AsyncSession, res: Resources, order_id: uuid.UUID, reason: str, agent: User, ip: str | None
) -> Order:
    """Staff "Close order": same rules as the buyer's cancel (whole checkout, gateway
    re-query first) with a required reason the buyer sees in chat."""
    _co, orders = await cancel_svc.cancel_group(
        db, res, order_id=order_id, actor=agent, by="staff", reason=reason, ip=ip
    )
    return next(o for o in orders if o.id == order_id)


async def admin_views(db: AsyncSession, orders: list[Order]) -> list[dict[str, Any]]:
    views = await order_views(db, orders, owner_id=None)
    buyer_ids = {o.buyer_id for o in orders}
    buyers = (
        {u.id: u for u in await db.scalars(select(User).where(User.id.in_(buyer_ids)))}
        if buyer_ids
        else {}
    )
    for o, v in zip(orders, views, strict=True):
        b = buyers.get(o.buyer_id)
        v["buyer"] = {
            "id": str(o.buyer_id),
            "email": b.email if b else "",
            "display_name": b.display_name if b else "",
        }
        v["source"] = o.source
        v["reseller_markup_minor"] = o.reseller_markup_minor
    return views


async def list_orders(
    db: AsyncSession,
    page: Page,
    status: str | None,
    q: str | None,
    tenant_id: uuid.UUID,
    buyer_id: uuid.UUID | None = None,
    reseller_id: uuid.UUID | None = None,
    overdue_manual: bool = False,
    channel: str | None = None,
) -> dict[str, Any]:
    stmt = select(Order).where(Order.tenant_id == tenant_id)
    if channel == "none":  # no payment method chosen yet
        stmt = stmt.where(Order.channel.is_(None))
    elif channel:
        stmt = stmt.where(Order.channel == channel)
    if overdue_manual:  # manual orders still awaiting delivery past paid_at + ETA
        default_eta = section(await tenant_settings(db, tenant_id), "delivery")["manual_eta_hours"]
        eta = func.coalesce(
            # a pre-order's promise is its window's end (snapshot in terms, U10)
            Order.terms["preorder"]["max_days"].as_integer() * 24,
            select(Product.delivery_eta_hours)
            .where(Product.id == Order.product_id, Product.tenant_id == tenant_id)
            .scalar_subquery(),
            default_eta,
        )
        stmt = stmt.where(
            Order.delivery_mode == "manual",
            Order.status == "paid",
            Order.paid_at.is_not(None),
            Order.paid_at + func.make_interval(0, 0, 0, 0, eta, 0, 0) < func.now(),
        )
    if buyer_id is not None:
        stmt = stmt.where(Order.buyer_id == buyer_id)
    if reseller_id is not None:
        stmt = stmt.where(Order.reseller_id == reseller_id)
    if status:
        stmt = stmt.where(Order.status == status)
    if q and q.strip():
        like = f"%{escape_like(q.strip().lower())}%"
        stmt = stmt.join(User, User.id == Order.buyer_id).where(
            or_(
                func.lower(Order.order_no).like(like, escape="\\"),
                func.lower(Order.title).like(like, escape="\\"),
                Order.checkout_id.in_(
                    select(Checkout.id).where(
                        Checkout.tenant_id == tenant_id,
                        func.lower(Checkout.checkout_no).like(like, escape="\\"),
                    )
                ),
                User.email.like(like, escape="\\"),
            )
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        await db.scalars(
            stmt.order_by(Order.created_at.desc(), Order.id)
            .offset(page.offset)
            .limit(page.page_size)
        )
    )
    return page.wrap(await admin_views(db, rows), int(total))


async def order_detail(
    db: AsyncSession, order_id: uuid.UUID, tenant_id: uuid.UUID
) -> dict[str, Any]:
    order = await db.scalar(select(Order).where(Order.id == order_id, Order.tenant_id == tenant_id))
    if order is None:
        raise NotFound("Order not found")
    (view,) = await admin_views(db, [order])
    product = (
        await get_scoped(db, Product, order.product_id, order.tenant_id)
        if order.product_id
        else None
    )
    floor = product.floor_price_minor if product else None  # per unit
    if product is not None and order.variant_id is not None:
        variant = await get_scoped(db, ProductVariant, order.variant_id, order.tenant_id)
        floor = variant.floor_price_minor if variant else floor
    view["floor_price"] = fmt(floor) if floor is not None else None
    if order.checkout_id is not None:
        siblings = list(
            await db.scalars(
                select(Order)
                .where(Order.checkout_id == order.checkout_id, Order.tenant_id == order.tenant_id)
                .order_by(Order.created_at, Order.id)
            )
        )
        view["checkout_orders"] = [
            {
                "id": str(o.id),
                "order_no": o.order_no,
                "title": o.title,
                "amount": fmt(o.amount_minor),
                "status": o.status,
            }
            for o in siblings
        ]
    refs = [order.order_no]
    if order.checkout_id is not None:
        co_no = await db.scalar(
            select(Checkout.checkout_no).where(
                Checkout.id == order.checkout_id, Checkout.tenant_id == order.tenant_id
            )
        )
        if co_no:
            refs.append(co_no)
    # an attempt whose outcome is unknown blocks pay/cancel until staff resolve it (v9 §1.3)
    unresolved = await db.scalars(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.tenant_id == order.tenant_id,
            PaymentAttempt.local_ref.in_(refs),
            PaymentAttempt.status.in_(("unknown", "preparing")),
        )
        .order_by(PaymentAttempt.created_at)
        .limit(10)
    )
    view["unresolved_attempts"] = [
        {"id": str(a.id), "status": a.status, "created_at": iso(a.created_at)} for a in unresolved
    ]
    pay = await payment_for_order(db, order)
    if order.status == "manual_review":
        # #72 B2: why it is held and which exit applies (accept needs a recorded payment)
        reason, by = await hold_reason(db, order)
        # a supplier-sourced order with a job is released through that job, not "accept"
        job_id = await db.scalar(
            select(ProcurementJob.id)
            .where(
                ProcurementJob.tenant_id == order.tenant_id,
                ProcurementJob.order_id == order.id,
            )
            .order_by(ProcurementJob.created_at.desc())
            .limit(1)
        )
        sms_state = (
            await _sms_session_state(db, order) if order.delivery_mode == "upstream_sms" else None
        )
        view["hold"] = {
            "reason": reason,
            "by": by,
            "has_payment": pay is not None,
            "job_id": str(job_id) if job_id else None,
            # the exits release_hold would take (a hint for the console; the server re-checks)
            "actions": _hold_actions(order, reason, pay, job_id is not None, sms_state),
            # issue #131: the money that arrived differs from the order (a staff price change)
            "paid_differs": pay is not None
            and pay.checkout_id is None
            and pay.amount_minor != order.amount_minor,
        }
    view["payment"] = (
        {
            "channel": pay.channel,
            "trade_no": pay.gateway_trade_no,
            "amount": fmt(pay.amount_minor),
            "currency": pay.currency,
            "scope": "checkout" if pay.checkout_id else "order",
            "at": iso(pay.created_at),
        }
        if pay
        else None
    )
    events = list(
        await db.scalars(
            select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id)
        )
    )
    actor_ids = {e.actor_id for e in events if e.actor_id}
    actors = (
        {u.id: u for u in await db.scalars(select(User).where(User.id.in_(actor_ids)))}
        if actor_ids
        else {}
    )
    view["events"] = [
        {
            "from": e.from_status,
            "to": e.to_status,
            "actor": (
                actors[e.actor_id].display_name
                if e.actor_id and e.actor_id in actors
                else e.actor_kind
            ),
            "reason": e.reason,
            "at": iso(e.created_at),
        }
        for e in events
    ]
    return view
