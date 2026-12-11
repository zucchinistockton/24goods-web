"""Outbox consumer: ``order.paid`` -> claim stock (FOR UPDATE SKIP LOCKED) -> delivered.

review-v12 M2: an ``upstream_cdk`` order never claims local stock. ``order.paid`` hands it to the
procurement process (``procure.requested``); procurement seals the bought code into
``card_stock`` (already ``sold`` for this order) and answers ``procure.fulfilled``, which is
delivered here exactly like an auto_card order, or ``procure.failed`` (-> ``manual_review``).
Delivery stays the only writer of ``paid -> delivered``.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import set_tenant, tenant_session
from app.core.money import fmt
from app.core.scoped import get_scoped
from app.delivery.context import DeliveryContext
from app.models import (
    AfterSales,
    Attachment,
    CardStock,
    Delivery,
    Message,
    Order,
    OrderEvent,
    Outbox,
    ProcurementJob,
    Product,
    SmsSession,
    Tenant,
    User,
)
from app.modules.chat.messages import order_card_messages, post_system
from app.modules.common.orderviews import order_views
from app.modules.common.sitedefaults import (
    AFTER_SALES_REOPEN_EXTENSION,
    delivery_deadlines,
    order_terms,
)
from app.modules.common.views import after_sales_view, message_view
from app.modules.content import contacts
from app.modules.orders.events import add_event, snapshot
from app.modules.realtime.publish import publish_after_sales, publish_message, publish_order

# the only tenant settings the deadline maths reads (staff-only sections never reach the worker)
_DEADLINE_KEYS = frozenset(
    {"after_sales_default", "after_sales_default_hours", "auto_confirm_hours"}
)

log = logging.getLogger("app.delivery.worker")

TOPIC = "order.paid"
REPLACE_TOPIC = "delivery.replace"
PROCURE_REQUESTED = "procure.requested"
PROCURE_FULFILLED = "procure.fulfilled"
PROCURE_FAILED = "procure.failed"
TOPICS = (TOPIC, REPLACE_TOPIC, PROCURE_FULFILLED, PROCURE_FAILED)
UPSTREAM_MODES = ("upstream_cdk", "upstream_vcc", "upstream_direct", "upstream_sms")
MAX_ATTEMPTS = 8


@dataclass
class JobResult:
    order: Order | None = None
    messages: list[Message] = field(default_factory=list)
    cards: list[Message] = field(default_factory=list)  # order_card messages to re-publish
    ticket: AfterSales | None = None


async def _contact_fallback(db: AsyncSession, order: Order) -> Message | None:
    """Owner 2026-12-11: when an order's placement fails, tell the buyer the other platforms they
    can reach us on — until now the thread they are waiting in was the only channel. Off unless
    the owner enabled it and configured at least one channel; the text is in the buyer's language
    because a system message is stored as text.

    No `chat.system.contact_channels` key exists in the client on purpose: adding one would hide
    this text behind a generic line.
    """
    if order.conversation_id is None:
        return None
    already = await db.scalar(
        select(Message.id)
        .where(
            Message.conversation_id == order.conversation_id,
            Message.tenant_id == order.tenant_id,
            Message.payload["event"].astext == "contact_channels",
            Message.payload["order_id"].astext == str(order.id),
        )
        .limit(1)
    )
    if already is not None:
        return None  # once per order: a retried job fails the same way, do not repeat the list
    # Tenant has no tenant_id: a primary-key lookup is the scoped lookup
    tenant = await db.get(Tenant, order.tenant_id)  # nosemgrep: tenant-scoped-get
    lang = await db.scalar(select(User.locale).where(User.id == order.buyer_id))
    text = contacts.failure_text(tenant.settings if tenant else None, lang or "en")
    if not text:
        return None
    return await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="contact_channels",
        text=text,
        order_id=str(order.id),
    )


def _variant(order: Order) -> tuple:  # type: ignore[type-arg]
    """A variant order claims only that variant's cards; a variant-less order only product-level
    cards (disjoint pools, v11 audit M1 — the same rule as the stock checks at order time)."""
    if order.variant_id is not None:
        return (CardStock.variant_id == order.variant_id,)
    return (CardStock.variant_id.is_(None),)


def _claimable():  # type: ignore[no-untyped-def]
    """Stock a buyer can still be delivered: available and not expired."""
    return (
        CardStock.status == "available",
        or_(CardStock.expires_at.is_(None), CardStock.expires_at > func.now()),
    )


async def handle_order_paid(db: AsyncSession, order_id: uuid.UUID) -> JobResult:
    order = await db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None or order.status != "paid":
        return JobResult(order)  # already handled, refunded, or under review: never re-deliver
    result = JobResult(order)
    if order.delivery_mode == "manual":
        # The notify pipeline already posted `paid` {awaiting_delivery: true}; staff deliver.
        result.order = None  # nothing changed: nothing to publish
        return result
    if order.delivery_mode in UPSTREAM_MODES:
        # bought from a supplier, never from the local pool (no card_stock claim here)
        db.add(
            Outbox(
                tenant_id=order.tenant_id,
                topic=PROCURE_REQUESTED,
                key=f"{order.id}:procure:{order.version}",
                payload={"order_id": str(order.id), "tenant_id": str(order.tenant_id)},
            )
        )
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.procurement_requested",
            target=f"order:{order.id}",
            detail={"mode": order.delivery_mode, "qty": order.qty},
        )
        result.order = None  # still paid: nothing to publish yet
        return result

    card_ids: list[uuid.UUID] = []
    if order.product_id is not None:
        card_ids = list(
            await db.scalars(
                select(CardStock.id)
                .where(CardStock.product_id == order.product_id, *_claimable(), *_variant(order))
                .order_by(CardStock.created_at, CardStock.id)
                .limit(order.qty)
                .with_for_update(skip_locked=True)
            )
        )
    return await _deliver_cards(db, order, card_ids, result, mode="auto_card")


async def _deliver_cards(
    db: AsyncSession,
    order: Order,
    card_ids: list[uuid.UUID],
    result: JobResult,
    *,
    mode: str,
    from_status: str = "paid",
) -> JobResult:
    """Bind ``card_ids`` to the order and deliver it (or hold it when they do not cover qty).
    Shared by the local pool (auto_card) and procured codes (upstream_cdk)."""
    before = snapshot(order)
    if len(card_ids) < order.qty:
        order.status = "manual_review"
        order.version += 1
        await add_event(
            db, order, from_status, "manual_review", actor_kind="system", reason="out_of_stock"
        )
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.out_of_stock",
            target=f"order:{order.id}",
            before=before,
            after=snapshot(order),
            detail={"needed": order.qty, "available": len(card_ids)},
            severity="warning",
        )
        event = "manual_review"
    else:
        if mode == "auto_card":
            await db.execute(
                update(CardStock)
                .where(CardStock.id.in_(card_ids))
                .values(status="sold", order_id=order.id)
            )
        db.add_all(
            Delivery(tenant_id=order.tenant_id, order_id=order.id, card_stock_id=cid, kind="card")
            for cid in card_ids
        )
        now = datetime.now(timezone.utc)
        product = (
            await get_scoped(db, Product, order.product_id, order.tenant_id)
            if order.product_id
            else None
        )
        # Tenant has no tenant_id: a primary-key lookup is the scoped lookup
        tenant = await db.get(Tenant, order.tenant_id)  # nosemgrep: tenant-scoped-get
        t_hours, t_months = order_terms(order, product)  # purchase-time snapshot (v8 F)
        order.after_sales_until, order.auto_confirm_at = delivery_deadlines(
            now,
            mode="auto_card",
            product_hours=t_hours,
            product_months=t_months,
            tenant_settings=(
                {k: v for k, v in (tenant.settings or {}).items() if k in _DEADLINE_KEYS}
                if tenant
                else None
            ),
        )
        order.status = "delivered"
        order.delivered_at = now
        order.version += 1
        await add_event(db, order, from_status, "delivered", actor_kind="system", reason=mode)
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="order.delivered",
            target=f"order:{order.id}",
            before=before,
            after=snapshot(order),
            detail={"mode": mode, "cards": len(card_ids)},
        )
        event = "delivered"
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event=event,
        order_id=str(order.id),
    )
    result.messages = [msg] if msg else []
    if event == "manual_review":  # out of stock: offer the other channels (owner 2026-12-11)
        fallback = await _contact_fallback(db, order)
        result.messages += [fallback] if fallback else []
    result.cards = await order_card_messages(db, order.conversation_id, order.id)
    return result


async def _held_by_procurement(db: AsyncSession, order: Order) -> bool:
    """The latest transition into ``manual_review`` was procurement's own hold."""
    reason = await db.scalar(
        select(OrderEvent.reason)
        .where(
            OrderEvent.order_id == order.id,
            OrderEvent.tenant_id == order.tenant_id,
            OrderEvent.to_status == "manual_review",
        )
        .order_by(OrderEvent.id.desc())
        .limit(1)
    )
    return reason == "procurement_failed"


async def handle_procured(db: AsyncSession, payload: dict) -> JobResult:
    """``procure.fulfilled``: deliver the codes procurement sealed for this order. Only rows that
    are ``sold`` to THIS order, not yet delivered, of this product/variant count; anything short
    of ``qty`` holds the order for staff (never a partial delivery)."""
    order = await db.scalar(
        select(Order).where(Order.id == uuid.UUID(str(payload["order_id"]))).with_for_update()
    )
    if order is None or order.delivery_mode not in UPSTREAM_MODES:
        return JobResult()
    held = order.status == "manual_review" and await _held_by_procurement(db, order)
    if order.status != "paid" and not held:  # refunded / held / delivered meanwhile
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.procured_ignored",
            target=f"order:{order.id}",
            detail={"status": order.status},
            severity="warning",
        )
        return JobResult()
    wanted = [uuid.UUID(str(c)) for c in payload.get("card_stock_ids") or []]
    delivered = select(Delivery.card_stock_id).where(Delivery.card_stock_id.is_not(None))
    card_ids = list(
        await db.scalars(
            select(CardStock.id)
            .where(
                CardStock.id.in_(wanted),
                CardStock.order_id == order.id,
                CardStock.product_id == order.product_id,
                CardStock.status == "sold",
                *_variant(order),
                CardStock.id.not_in(delivered),
            )
            .order_by(CardStock.created_at, CardStock.id)
            .with_for_update()
        )
    )
    if len(card_ids) != order.qty:
        if held:  # still short: the hold stands, nothing changes
            return JobResult()
        card_ids = []  # hold, do not deliver a part
    if held:
        # a stale procure.failed held the order although every unit ended up bound: release it
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.procured_after_hold",
            target=f"order:{order.id}",
            detail={"cards": len(card_ids)},
            severity="warning",
        )
    return await _deliver_cards(
        db,
        order,
        card_ids,
        JobResult(order),
        mode=order.delivery_mode,
        from_status="manual_review" if held else "paid",
    )


async def handle_procure_failed(db: AsyncSession, payload: dict) -> JobResult:
    """``procure.failed``: the supplier side needs staff -> ``manual_review`` + buyer message."""
    order = await db.scalar(
        select(Order).where(Order.id == uuid.UUID(str(payload["order_id"]))).with_for_update()
    )
    if order is None or order.delivery_mode not in UPSTREAM_MODES or order.status != "paid":
        return JobResult()
    # a stale event (the job was retried, fulfilled or voided since) must not hold the order
    if order.delivery_mode == "upstream_sms":
        # ADR-057: no procurement job exists for an SMS order; its session decides
        unresolved = select(func.count(SmsSession.id)).where(
            SmsSession.tenant_id == order.tenant_id,
            SmsSession.order_id == order.id,
            SmsSession.state == "failed",
        )
    else:
        unresolved = select(func.count(ProcurementJob.id)).where(
            ProcurementJob.tenant_id == order.tenant_id,
            ProcurementJob.order_id == order.id,
            ProcurementJob.state.in_(("needs_manual", "failed")),
        )
        if payload.get("job_id"):
            unresolved = unresolved.where(ProcurementJob.id == uuid.UUID(str(payload["job_id"])))
    if not await db.scalar(unresolved):
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.procurement_failed_stale",
            target=f"order:{order.id}",
            detail={"reason": str(payload.get("reason") or "")[:64]},
        )
        return JobResult()
    reason = "procurement_failed"
    detail = str(payload.get("reason") or "")[:64]
    before = snapshot(order)
    order.status = "manual_review"
    order.version += 1
    await add_event(db, order, "paid", "manual_review", actor_kind="system", reason=reason)
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="delivery.procurement_failed",
        target=f"order:{order.id}",
        before=before,
        after=snapshot(order),
        detail={"reason": detail},
        severity="warning",
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        # the buyer is told plainly that half price was not granted (a refund follows)
        event="half_price_refused" if detail in HALF_REFUSALS else "manual_review",
        order_id=str(order.id),
    )
    result = JobResult(order)
    result.messages = [msg] if msg else []
    # the placement itself failed: this is exactly the case the owner asked us to cover
    fallback = await _contact_fallback(db, order)
    result.messages += [fallback] if fallback else []
    result.cards = await order_card_messages(db, order.conversation_id, order.id)
    return result


HALF_REFUSALS = ("half_price_ineligible", "half_price_check_refused")


async def handle_replace(db: AsyncSession, payload: dict) -> JobResult:
    """after-sales ``replace`` on an auto_card order: void the reported card(s) with reason
    ``defective``, claim fresh stock for the SAME order, deliver, close the ticket."""
    order = await db.scalar(
        select(Order).where(Order.id == uuid.UUID(str(payload["order_id"]))).with_for_update()
    )
    ticket = await db.scalar(
        select(AfterSales)
        .where(AfterSales.id == uuid.UUID(str(payload["after_sales_id"])))
        .with_for_update()
    )
    if (
        order is None
        or ticket is None
        or ticket.order_id != order.id
        or ticket.status != "processing"  # already handled, or staff closed it meanwhile
        or order.delivery_mode != "auto_card"
        or order.status not in ("delivered", "completed")
    ):
        return JobResult()
    wanted = {uuid.UUID(str(c)) for c in payload.get("card_ids") or []}
    stmt = (
        select(CardStock.id)
        .join(Delivery, Delivery.card_stock_id == CardStock.id)
        .where(Delivery.order_id == order.id, CardStock.order_id == order.id)
        .where(CardStock.status != "void")
        .order_by(Delivery.created_at, CardStock.id)
        .with_for_update(of=CardStock)
    )
    old_ids = [cid for cid in await db.scalars(stmt) if not wanted or cid in wanted]
    result = JobResult(order, ticket=ticket)
    actor_id = uuid.UUID(str(payload["actor_id"])) if payload.get("actor_id") else None
    actor_role = str(payload.get("actor_role") or "system")
    if not old_ids:  # nothing replaceable (all void already, or ids don't match): tell staff
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.replace_no_cards",
            actor_id=actor_id,
            actor_role=actor_role,
            target=f"after_sales:{ticket.id}",
            detail={"order_id": str(order.id)},
            severity="warning",
        )
        msg = await post_system(
            db,
            tenant_id=order.tenant_id,
            conversation_id=order.conversation_id,
            event="after_sales_replace_failed",
            order_id=str(order.id),
            after_sales_id=str(ticket.id),
        )
        result.messages = [msg] if msg else []
        return result
    new_ids = list(
        await db.scalars(
            select(CardStock.id)
            .where(CardStock.product_id == order.product_id, *_claimable(), *_variant(order))
            .order_by(CardStock.created_at, CardStock.id)
            .limit(len(old_ids))
            .with_for_update(skip_locked=True)
        )
    )
    if len(new_ids) < len(old_ids):  # not enough stock: leave the ticket open for staff
        await audit(
            db,
            tenant_id=order.tenant_id,
            action="delivery.replace_out_of_stock",
            target=f"order:{order.id}",
            detail={"needed": len(old_ids), "available": len(new_ids)},
            severity="warning",
        )
        msg = await post_system(
            db,
            tenant_id=order.tenant_id,
            conversation_id=order.conversation_id,
            event="after_sales_replace_failed",
            order_id=str(order.id),
            after_sales_id=str(ticket.id),
        )
        result.messages = [msg] if msg else []
        return result
    now = datetime.now(timezone.utc)
    for old, new in zip(old_ids, new_ids, strict=True):
        await db.execute(
            update(CardStock)
            .where(CardStock.id == old)
            .values(status="void", void_reason="defective", voided_at=now, replaced_by=new)
        )
    await db.execute(
        update(CardStock).where(CardStock.id.in_(new_ids)).values(status="sold", order_id=order.id)
    )
    db.add_all(
        Delivery(tenant_id=order.tenant_id, order_id=order.id, card_stock_id=cid, kind="card")
        for cid in new_ids
    )
    if order.status == "delivered":
        order.auto_confirm_at = max(
            order.auto_confirm_at or now, now + AFTER_SALES_REOPEN_EXTENSION
        )
    order.version += 1
    ticket.status = "replaced"
    ticket.resolved_at = now
    ticket.resolved_by = actor_id
    ticket.updated_at = now
    await audit(
        db,
        tenant_id=order.tenant_id,
        action="aftersales.replaced",
        actor_id=actor_id,
        actor_role=actor_role,
        target=f"after_sales:{ticket.id}",
        before={"status": "processing"},
        after={"status": "replaced"},
        detail={"order_id": str(order.id), "cards": len(new_ids), "mode": "auto_card"},
    )
    msg = await post_system(
        db,
        tenant_id=order.tenant_id,
        conversation_id=order.conversation_id,
        event="after_sales_replaced",
        order_id=str(order.id),
        after_sales_id=str(ticket.id),
    )
    result.messages = [msg] if msg else []
    return result


async def _dispatch(db: AsyncSession, row: Outbox) -> JobResult:
    if row.topic == REPLACE_TOPIC:
        return await handle_replace(db, row.payload)
    if row.topic == PROCURE_FULFILLED:
        return await handle_procured(db, row.payload)
    if row.topic == PROCURE_FAILED:
        return await handle_procure_failed(db, row.payload)
    return await handle_order_paid(db, uuid.UUID(str(row.payload["order_id"])))


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(300, 2**attempts))


async def process_one(ctx: DeliveryContext) -> bool:
    """Process at most one outbox row. Returns False when the queue is empty."""
    async with tenant_session(ctx.maker, None) as db:
        row = await db.scalar(
            select(Outbox)
            .where(
                Outbox.processed_at.is_(None),
                Outbox.topic.in_(TOPICS),
                Outbox.available_at <= func.now(),
            )
            .order_by(Outbox.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            await db.rollback()
            return False
        outbox_id, tenant_id = row.id, row.tenant_id
        await set_tenant(db, tenant_id)
        result = JobResult()
        try:
            async with db.begin_nested():
                result = await _dispatch(db, row)
            failed: str | None = None
        except Exception as exc:  # job failure must not kill the loop; retried with backoff
            failed = type(exc).__name__
            log.error("outbox job failed id=%s error=%s", outbox_id, failed)
        row = await get_scoped(db, Outbox, outbox_id, tenant_id, populate_existing=True)
        assert row is not None
        now = datetime.now(timezone.utc)
        if failed is None:
            row.processed_at = now
        else:
            row.attempts += 1
            row.last_error = failed[:200]
            row.available_at = now + _backoff(row.attempts)
            if row.attempts >= MAX_ATTEMPTS:
                row.processed_at = now
                await audit(
                    db,
                    tenant_id=tenant_id,
                    action="delivery.job_dead",
                    target=f"outbox:{outbox_id}",
                    detail={"error": failed},
                    severity="critical",
                )
            result = JobResult()
        await db.commit()
    await _publish(ctx, result)
    return True


async def _publish(ctx: DeliveryContext, result: JobResult) -> None:
    order = result.order
    if order is None:
        return
    async with tenant_session(ctx.maker, order.tenant_id) as db:
        buyer_locale = await db.scalar(select(User.locale).where(User.id == order.buyer_id))
        (bview,) = await order_views(
            db, [order], owner_id=order.buyer_id, lang=buyer_locale or "en"
        )
        (sview,) = await order_views(db, [order], owner_id=None, lang="en")
        ticket_view = None
        if result.ticket is not None:
            att_ids = list(result.ticket.attachment_ids)
            atts = (
                list(await db.scalars(select(Attachment).where(Attachment.id.in_(att_ids))))
                if att_ids
                else []
            )
            ticket_view = after_sales_view(result.ticket, atts, order.order_no)
    await publish_order(ctx.redis, order.tenant_id, order.buyer_id, bview, sview)
    if ticket_view is not None:
        await publish_after_sales(
            ctx.redis, order.tenant_id, order.buyer_id, ticket_view, ticket_view
        )
    overlay = {"status": order.status, "amount": fmt(order.amount_minor)}
    for card in result.cards:  # same message id, fresh status (client replaces by id)
        view = message_view(card, sender_name=None, payload_overlay=overlay)
        await publish_message(ctx.redis, order.tenant_id, order.buyer_id, view)
    for msg in result.messages:
        await publish_message(
            ctx.redis, order.tenant_id, order.buyer_id, message_view(msg, sender_name=None)
        )


async def drain(ctx: DeliveryContext, limit: int = 1000) -> int:
    n = 0
    while n < limit and await process_one(ctx):
        n += 1
    return n


async def run_worker(ctx: DeliveryContext, stop: asyncio.Event) -> None:
    log.info("outbox consumer started")
    while not stop.is_set():
        try:
            await drain(ctx, limit=100)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # DB/Redis outage: keep polling
            log.error("outbox poll failed error=%s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=ctx.settings.outbox_poll_s)
        except asyncio.TimeoutError:
            pass
