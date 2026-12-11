from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Select, and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import Conflict, InvalidState, NotFound, Validation
from app.core.i18n import pick
from app.core.money import fmt
from app.core.resources import Resources
from app.core.scoped import get_scoped, session_tenant
from app.core.security import STAFF_ROLES
from app.models import (
    Attachment,
    Conversation,
    ConversationPin,
    Message,
    Order,
    Product,
    Quote,
    User,
)
from app.modules.catalog.service import get_active_product
from app.modules.chat.messages import ensure_open_conversation, insert_message
from app.modules.common.views import (
    avatar_preset,
    avatar_url,
    iso,
    message_view,
    product_card_payload,
)
from app.modules.realtime.publish import publish as _publish
from app.modules.realtime.publish import (
    publish_conversation,
    publish_message,
    staff_channel,
    user_channel,
)
from app.modules.realtime.publish import publish_typing as _pub_typing
from app.modules.uploads.service import text_preview
from app.modules.uploads.storage import FileStore

MAX_PAGE = 100
# a pinned list stops being a short list well before this; the cap just bounds the table
MAX_PINS = 20
PIN_EVENTS = ("message_pinned", "message_unpinned")
REPLY_PREVIEW = 120
TYPE_PREVIEW = {"image": "[image]", "voice": "[voice]", "file": "[file]"}


async def build_reply(db: AsyncSession, conv: Conversation, reply_to: int) -> dict[str, Any]:
    """The ``payload.reply_to`` snapshot of a message in the SAME conversation (tenant-scoped);
    redacted / recalled messages cannot be replied to."""
    target = await db.scalar(
        select(Message).where(
            Message.id == reply_to,
            Message.conversation_id == conv.id,
            Message.tenant_id == conv.tenant_id,
        )
    )
    if (
        target is None
        or (target.payload or {}).get("redacted")
        or target.type in ("system", "order_card", "quote_card")
    ):
        raise Validation("Cannot reply to this message", code="reply_invalid")
    sender = (
        await get_scoped(db, User, target.sender_id, conv.tenant_id) if target.sender_id else None
    )
    if target.type == "text":
        preview = (target.text or "")[:REPLY_PREVIEW]
    else:
        preview = TYPE_PREVIEW.get(target.type, "")
    return {
        "id": target.id,
        "sender_name": sender.display_name if sender else "",
        "sender_role": target.sender_role,
        "preview": preview,
        "type": target.type,
    }


async def pinned_messages(db: AsyncSession, conv: Conversation) -> list[dict[str, Any]]:
    rows = list(
        await db.scalars(
            select(Message)
            .where(
                Message.tenant_id == conv.tenant_id,
                Message.conversation_id == conv.id,
                Message.payload["pinned"].as_boolean().is_(True),
            )
            .order_by(Message.id.desc())
            .limit(3)
        )
    )
    return await message_views(db, rows)


async def users_by_id(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, User]:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    rows = await db.scalars(select(User).where(User.id.in_(ids)))
    return {u.id: u for u in rows}


async def message_views(db: AsyncSession, msgs: list[Message]) -> list[dict[str, Any]]:
    if not msgs:
        return []
    users = await users_by_id(db, {m.sender_id for m in msgs if m.sender_id})
    att_ids = {m.attachment_id for m in msgs if m.attachment_id}
    atts: dict[uuid.UUID, Attachment] = {}
    if att_ids:
        atts = {
            a.id: a for a in await db.scalars(select(Attachment).where(Attachment.id.in_(att_ids)))
        }
    quote_ids: set[uuid.UUID] = set()
    order_ids: set[uuid.UUID] = set()
    for m in msgs:
        p = m.payload or {}
        if m.type == "quote_card" and p.get("quote_id"):
            quote_ids.add(uuid.UUID(p["quote_id"]))
        if m.type == "order_card" and p.get("order_id"):
            order_ids.add(uuid.UUID(p["order_id"]))
    quotes = (
        {q.id: q for q in await db.scalars(select(Quote).where(Quote.id.in_(quote_ids)))}
        if quote_ids
        else {}
    )
    orders = (
        {o.id: o for o in await db.scalars(select(Order).where(Order.id.in_(order_ids)))}
        if order_ids
        else {}
    )
    out = []
    for m in msgs:
        overlay: dict[str, Any] | None = None
        p = m.payload or {}
        if m.type == "quote_card" and p.get("quote_id"):
            q = quotes.get(uuid.UUID(p["quote_id"]))
            if q is not None:
                overlay = {
                    "status": q.status,
                    "order_id": str(q.order_id) if q.order_id else None,
                    "expires_at": iso(q.expires_at),
                }
        elif m.type == "order_card" and p.get("order_id"):
            o = orders.get(uuid.UUID(p["order_id"]))
            if o is not None:
                overlay = {"status": o.status, "amount": fmt(o.amount_minor)}
        sender = users.get(m.sender_id) if m.sender_id else None
        out.append(
            message_view(
                m,
                sender_name=sender.display_name if sender else None,
                sender_avatar=avatar_url(sender),
                sender_preset=avatar_preset(sender),
                attachment=atts.get(m.attachment_id) if m.attachment_id else None,
                payload_overlay=overlay,
            )
        )
    return out


def pinned_first(stmt: Select[Any], viewer_id: uuid.UUID) -> Select[Any]:
    """Order a conversation list "my pins first, then most recent activity" (owner 2026-12-11).

    Automatic order notifications bump ``updated_at``, which pushed live customer-service and
    after-sales threads out of sight. The join is on the VIEWER's own pins, so the order is
    personal; ``Conversation.id`` keeps paging stable when two rows share a timestamp.
    """
    p = aliased(ConversationPin)
    return stmt.outerjoin(
        p,
        and_(
            p.conversation_id == Conversation.id,
            p.user_id == viewer_id,
            p.tenant_id == Conversation.tenant_id,
        ),
    ).order_by(p.conversation_id.is_(None), Conversation.updated_at.desc(), Conversation.id)


async def pinned_ids(
    db: AsyncSession, conv_ids: list[uuid.UUID], viewer_id: uuid.UUID
) -> set[uuid.UUID]:
    if not conv_ids:
        return set()
    rows = await db.scalars(
        select(ConversationPin.conversation_id).where(
            ConversationPin.conversation_id.in_(conv_ids),
            ConversationPin.user_id == viewer_id,
        )
    )
    return set(rows)


async def set_pin(db: AsyncSession, conv: Conversation, viewer_id: uuid.UUID, on: bool) -> bool:
    """Pin/unpin for one viewer. Idempotent: pinning twice is not an error, nor is unpinning
    something that was never pinned. The caller must already have proved the viewer may read
    ``conv``. Returns the resulting state."""
    if not on:
        await db.execute(
            delete(ConversationPin).where(
                ConversationPin.conversation_id == conv.id,
                ConversationPin.user_id == viewer_id,
            )
        )
        await db.commit()
        return False
    if not await pinned_ids(db, [conv.id], viewer_id):
        held = await db.scalar(
            select(func.count())
            .select_from(ConversationPin)
            .where(ConversationPin.user_id == viewer_id)
        )
        if int(held or 0) >= MAX_PINS:
            raise Validation(f"At most {MAX_PINS} pinned conversations", code="pin_limit")
    await db.execute(
        insert(ConversationPin)
        .values(tenant_id=conv.tenant_id, conversation_id=conv.id, user_id=viewer_id)
        .on_conflict_do_nothing(index_elements=["conversation_id", "user_id"])
    )
    await db.commit()
    return True


async def conversation_views(
    db: AsyncSession,
    convs: list[Conversation],
    *,
    viewer: str,
    lang: str,
    viewer_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """``viewer_id`` is who is looking, for their own pins. Without it ``pinned`` is None, which
    means "unknown" — the realtime broadcast goes to every staff member at once, so the client
    keeps the flag it already has rather than trusting a shared payload."""
    if not convs:
        return []
    pins = await pinned_ids(db, [c.id for c in convs], viewer_id) if viewer_id else set()
    users = await users_by_id(
        db,
        {c.buyer_id for c in convs} | {c.assigned_agent_id for c in convs if c.assigned_agent_id},
    )
    pids = {c.product_id for c in convs if c.product_id}
    products = (
        {p.id: p for p in await db.scalars(select(Product).where(Product.id.in_(pids)))}
        if pids
        else {}
    )
    last_ids = [c.last_message_id for c in convs if c.last_message_id]
    last_msgs = (
        list(await db.scalars(select(Message).where(Message.id.in_(last_ids)))) if last_ids else []
    )
    last_views = {v["id"]: v for v in await message_views(db, last_msgs)}
    ids = [c.id for c in convs]
    if viewer == "buyer":
        cond = and_(
            Message.id > Conversation.buyer_last_read_id,
            Message.sender_role != "buyer",
            # "X pinned a message" lines are not worth an unread badge
            func.coalesce(Message.payload["event"].astext, "").notin_(PIN_EVENTS),
        )
    else:
        # a new order card is as unread-worthy as a buyer message (CS must see every order)
        cond = and_(
            Message.id > Conversation.staff_last_read_id,
            or_(Message.sender_role == "buyer", Message.type == "order_card"),
        )
    unread_rows = await db.execute(
        select(Message.conversation_id, func.count(Message.id))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Message.conversation_id.in_(ids), cond)
        .group_by(Message.conversation_id)
    )
    unread = {cid: int(n) for cid, n in unread_rows.all()}
    # owner 2026-11-22: "awaiting reply" = the buyer's last message is newer than staff's last one
    # (an inbox tag + filter, separate from the unread dot, which opening the chat clears)
    last_rows = await db.execute(
        select(
            Message.conversation_id,
            func.max(Message.id).filter(Message.sender_role == "buyer"),
            func.max(Message.id).filter(Message.sender_role.in_(("agent", "admin"))),
        )
        .where(Message.conversation_id.in_(ids))
        .group_by(Message.conversation_id)
    )
    awaiting = {cid: bool(b) and (s_ or 0) < b for cid, b, s_ in last_rows.all()}
    out = []
    for c in convs:
        buyer = users.get(c.buyer_id)
        agent = users.get(c.assigned_agent_id) if c.assigned_agent_id else None
        product = products.get(c.product_id) if c.product_id else None
        out.append(
            {
                "id": str(c.id),
                "buyer": {
                    "id": str(c.buyer_id),
                    "display_name": buyer.display_name if buyer else "",
                    "avatar_url": avatar_url(buyer),
                    "avatar_preset": avatar_preset(buyer),
                },
                "product": product_card_payload(product, lang) if product else None,
                "status": c.status,
                "assigned_agent": (
                    {
                        "id": str(agent.id),
                        "display_name": agent.display_name,
                        "avatar_url": avatar_url(agent),
                        "avatar_preset": avatar_preset(agent),
                    }
                    if agent
                    else None
                ),
                "last_message": last_views.get(c.last_message_id) if c.last_message_id else None,
                "unread": unread.get(c.id, 0),
                "awaiting_reply": awaiting.get(c.id, False),
                "pinned": (c.id in pins) if viewer_id else None,
                # read receipts: how far the OTHER side has read (message id)
                "peer_read_id": c.staff_last_read_id if viewer == "buyer" else c.buyer_last_read_id,
                "updated_at": iso(c.updated_at),
            }
        )
    return out


async def broadcast(
    res: Resources, db: AsyncSession, conv: Conversation, msgs: list[Message]
) -> None:
    """Publish message(s) + refreshed conversation summaries (call after commit)."""
    await db.refresh(conv)
    for view in await message_views(db, msgs):
        await publish_message(res.redis, conv.tenant_id, conv.buyer_id, view)
    buyer = await get_scoped(db, User, conv.buyer_id, conv.tenant_id)
    lang = buyer.locale if buyer else "en"
    (bview,) = await conversation_views(db, [conv], viewer="buyer", lang=lang)
    (sview,) = await conversation_views(db, [conv], viewer="staff", lang=lang)
    await publish_conversation(res.redis, conv.tenant_id, conv.buyer_id, bview, sview)


async def buyer_conversation(db: AsyncSession, conv_id: uuid.UUID, user: User) -> Conversation:
    conv = await get_scoped(db, Conversation, conv_id, user.tenant_id)
    if conv is None or conv.buyer_id != user.id:
        raise NotFound("Conversation not found")  # no existence oracle for IDOR probes
    return conv


async def staff_conversation(db: AsyncSession, conv_id: uuid.UUID) -> Conversation:
    conv = await get_scoped(db, Conversation, conv_id, session_tenant(db))
    if conv is None:
        raise NotFound("Conversation not found")
    return conv


async def open_conversation_for(db: AsyncSession, buyer: User) -> Conversation | None:
    return await db.scalar(
        select(Conversation).where(Conversation.buyer_id == buyer.id, Conversation.status == "open")
    )


async def conversation_id_for_order(db: AsyncSession, buyer: User) -> uuid.UUID | None:
    """The conversation an order attaches to: the buyer's open one, created if missing so
    customer service sees every order (idempotent under concurrency via the partial unique
    index; no commit here). Staff accounts never get buyer conversations."""
    if buyer.role in STAFF_ROLES:
        return None
    return await ensure_open_conversation(db, tenant_id=buyer.tenant_id, buyer_id=buyer.id)


async def find_or_create(
    db: AsyncSession,
    buyer: User,
    product_id: uuid.UUID | None,
    reseller_id: uuid.UUID | None = None,
) -> tuple[Conversation, list[Message]]:
    if buyer.role in STAFF_ROLES:
        raise Validation("Staff accounts cannot open buyer conversations")
    product = await get_active_product(db, product_id) if product_id else None
    await db.execute(
        insert(Conversation)
        .values(
            tenant_id=buyer.tenant_id,
            buyer_id=buyer.id,
            status="open",
            reseller_id=reseller_id,  # storefront the buyer came from (CS context); new rows only
        )
        .on_conflict_do_nothing(
            # Literal predicate: a bound parameter breaks index inference under generic plans.
            index_elements=["tenant_id", "buyer_id"],
            index_where=text("status = 'open'"),
        )
    )
    conv = await open_conversation_for(db, buyer)
    assert conv is not None
    new_msgs: list[Message] = []
    # Compare with the last product card actually in the thread, not conv.product_id: staff
    # can post cards for other products (v4) without changing conv.product_id, and a buyer
    # coming back to the earlier product must get its card again.
    last_card = (
        await db.scalar(
            select(Message.payload)
            .where(Message.conversation_id == conv.id, Message.type == "product_card")
            .order_by(Message.id.desc())
            .limit(1)
        )
        if product is not None
        else None
    )
    if product is not None and (last_card or {}).get("product_id") != str(product.id):
        msg, _ = await insert_message(
            db,
            tenant_id=buyer.tenant_id,
            conversation_id=conv.id,
            sender_id=buyer.id,
            sender_role="buyer",
            type="product_card",
            payload=product_card_payload(product, buyer.locale),
        )
        await db.execute(
            update(Conversation)
            .where(Conversation.id == conv.id)
            .values(product_id=product.id, buyer_last_read_id=msg.id)
        )
        new_msgs.append(msg)
    await db.commit()
    await db.refresh(conv)
    return conv, new_msgs


async def list_messages(
    db: AsyncSession,
    conv: Conversation,
    after_id: int | None,
    before_id: int | None,
    limit: int,
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, MAX_PAGE))
    stmt = select(Message).where(Message.conversation_id == conv.id)
    if before_id is not None:
        rows = list(
            await db.scalars(
                stmt.where(Message.id < before_id).order_by(Message.id.desc()).limit(limit)
            )
        )
        rows.reverse()
    elif after_id is not None:
        rows = list(
            await db.scalars(stmt.where(Message.id > after_id).order_by(Message.id).limit(limit))
        )
    else:
        rows = list(await db.scalars(stmt.order_by(Message.id.desc()).limit(limit)))
        rows.reverse()
    return await message_views(db, rows)


async def send_user_message(
    db: AsyncSession,
    conv: Conversation,
    sender: User,
    *,
    role: str,
    type: str,
    text: str | None,
    attachment_id: uuid.UUID | None,
    client_msg_id: str,
    store: FileStore | None = None,
    product_id: uuid.UUID | None = None,
    reply_to: int | None = None,
) -> tuple[Message, bool]:
    payload: dict[str, Any] | None = None
    await db.scalar(
        select(Conversation)
        .where(Conversation.id == conv.id, Conversation.tenant_id == sender.tenant_id)
        .with_for_update()
    )
    existing = await db.scalar(
        select(Message).where(
            Message.sender_id == sender.id, Message.client_msg_id == client_msg_id
        )
    )
    if existing is not None:
        if existing.conversation_id != conv.id:
            raise Conflict("client_msg_id already used")
        return existing, False
    if conv.status != "open":
        raise InvalidState("Conversation is closed")
    if type == "product_card":
        # staff push a product link; the payload comes from the product row, never the client
        if role != "agent":
            raise Validation("product_card messages are staff-only")
        if product_id is None:
            raise Validation("product_id is required")
        product = await get_active_product(db, product_id)  # active + same tenant (RLS)
        buyer = await get_scoped(db, User, conv.buyer_id, conv.tenant_id)
        payload = product_card_payload(product, buyer.locale if buyer else "en")
        text = None
        attachment_id = None
    elif type == "text":
        text = (text or "").strip()
        if not text:
            raise Validation("text is required")
        if len(text) > 2000:
            raise Validation("text must be at most 2000 characters")
        attachment_id = None
    else:
        if attachment_id is None:
            raise Validation("attachment_id is required")
        att = await db.scalar(
            select(Attachment)
            .where(Attachment.id == attachment_id, Attachment.tenant_id == sender.tenant_id)
            .with_for_update()
        )
        if (
            att is None
            or att.deleted_at is not None
            or att.owner_id != sender.id
            or att.kind != type
            or att.purpose != "chat"
        ):
            raise NotFound("Attachment not found")
        text = None
        if type == "file":
            if store is None:
                raise Validation("file messages are not available")
            payload = {
                "name": att.name or "message.txt",
                "bytes": att.bytes,
                "preview": await text_preview(store, att),
            }
    if reply_to is not None:
        if type == "product_card":
            raise Validation("product_card messages cannot be replies")
        payload = {**(payload or {}), "reply_to": await build_reply(db, conv, reply_to)}
    msg, created = await insert_message(
        db,
        tenant_id=conv.tenant_id,
        conversation_id=conv.id,
        sender_id=sender.id,
        sender_role=role,
        type=type,
        text=text,
        attachment_id=attachment_id,
        payload=payload,
        client_msg_id=client_msg_id,
    )
    if created:
        column = "buyer_last_read_id" if role == "buyer" else "staff_last_read_id"
        values: dict[str, Any] = {column: msg.id}
        if role == "agent" and conv.assigned_agent_id is None:
            values["assigned_agent_id"] = sender.id
        await db.execute(update(Conversation).where(Conversation.id == conv.id).values(**values))
    if not created and msg.conversation_id != conv.id:  # lost a race on client_msg_id
        await db.rollback()
        raise Conflict("client_msg_id already used")
    await db.commit()
    return msg, created


async def mark_read(
    db: AsyncSession, conv: Conversation, message_id: int, viewer: str, redis: Any = None
) -> None:
    """Advance the viewer's read marker; with ``redis`` the other side (and other staff) get a
    ``read`` event (owner 2026-11-22: read receipts, and the staff unread dot clears for all)."""
    upto = min(message_id, conv.last_message_id or 0)
    column = (
        Conversation.buyer_last_read_id if viewer == "buyer" else Conversation.staff_last_read_id
    )
    await db.execute(
        update(Conversation)
        .where(Conversation.id == conv.id)
        .values({column: func.greatest(column, upto)})
    )
    await db.commit()
    if redis is not None and upto > 0:
        data = {"conversation_id": str(conv.id), "role": viewer, "upto": upto}
        if viewer == "buyer":
            await _publish(redis, staff_channel(conv.tenant_id), "read", data)
        else:
            await _publish(redis, user_channel(conv.buyer_id), "read", data)
            await _publish(redis, staff_channel(conv.tenant_id), "read", data)


def resolve_title(product: Product | None, lang: str) -> str:
    return pick(product.title_i18n, lang) if product else ""


async def publish_typing(res: Resources, conv: Conversation, user: User, *, role: str) -> None:
    until = datetime.now(timezone.utc) + timedelta(seconds=6)
    await _pub_typing(
        res.redis,
        conv.tenant_id,
        conv.buyer_id,
        to_staff=role == "buyer",
        data={
            "conversation_id": str(conv.id),
            "role": role,
            "name": user.display_name,
            "until": iso(until),
        },
    )
