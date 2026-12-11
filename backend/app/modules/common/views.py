"""JSON views matching docs/api-contract.md. Pure functions over model rows so both the
API and the delivery service emit identical shapes."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.core.i18n import pick
from app.core.markdown import render
from app.core.money import fmt
from app.core.settings_v5 import manual_eta_hours
from app.models import AfterSales, Attachment, Message, Order, Product, User
from app.modules.catalog import preorder as preorder_svc
from app.modules.common.buyerinput import admin_config, public_config
from app.modules.common.modes import CODE_MODES, STOCKED_MODES
from app.modules.common.sitedefaults import resolve_after_sales_hours, resolve_after_sales_months
from app.modules.payments.channels import fee_rate

REVEALABLE = frozenset({"delivered", "completed"})


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat().replace("+00:00", "Z")


def file_url(attachment_id: object) -> str:
    return f"/api/v1/files/{attachment_id}"


def attachment_view(a: Attachment | None) -> dict[str, Any] | None:
    if a is None:
        return None
    out: dict[str, Any] = {
        "id": str(a.id),
        "url": file_url(a.id),
        "mime": a.mime,
        "bytes": a.bytes,
        "kind": a.kind,
    }
    if a.name:
        out["name"] = a.name
    if a.width is not None:
        out["width"] = a.width
    if a.height is not None:
        out["height"] = a.height
    if a.duration_ms is not None:
        out["duration_ms"] = a.duration_ms
    return out


def avatar_url(u: User | None) -> str | None:
    """Same-origin, authenticated URL; ``v`` busts caches when the avatar changes."""
    if u is None or not u.avatar_key:
        return None
    return f"/api/v1/avatars/{u.id}?v={u.avatar_key[:8]}"


def avatar_preset(u: User | None) -> str | None:
    """Generic preset id (``p01``..); only meaningful when no upload exists."""
    if u is None or u.avatar_key:
        return None
    return u.avatar_preset


def user_view(u: User) -> dict[str, Any]:
    # The `<handle>@instant.invalid` placeholder is an internal login key, never shown.
    email = "" if u.email.endswith("@instant.invalid") else u.email
    return {
        "id": str(u.id),
        "email": email,
        "display_name": u.display_name,
        "role": u.role,
        "locale": u.locale,
        "is_instant": u.is_instant,
        "handle": u.handle,
        "avatar_url": avatar_url(u),
        "avatar_preset": avatar_preset(u),
    }


def product_summary(
    p: Product, lang: str, stock: int | None, tenant_settings: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "title": pick(p.title_i18n, lang),
        "cover": p.images[0] if p.images else None,
        "price": fmt(p.price_minor),
        "currency": p.currency,
        "delivery_mode": p.delivery_mode,
        "stock": p.manual_stock
        if p.delivery_mode == "manual"
        else (stock if p.delivery_mode in STOCKED_MODES else None),
        "category": p.category,
        "sold": p.sold,
        "after_sales_hours": resolve_after_sales_hours(
            p.after_sales_hours, tenant_settings, p.after_sales_months
        ),
        "after_sales_months": resolve_after_sales_months(
            p.after_sales_hours, p.after_sales_months, tenant_settings
        ),
        # manual delivery promise (hours); never cost/source (staff-only)
        "delivery_eta_hours": manual_eta_hours(tenant_settings, p.delivery_eta_hours)
        if p.delivery_mode == "manual"
        else None,
        # lists carry the order-information form too: quick buy from Home/Search must ask for it
        "buyer_input": public_config(p.buyer_input, lang),
        # pre-order window shown before paying (U10); None when not a (current) pre-order
        "preorder": preorder_svc.public_view(p, lang),
        # ADR-063: the only channels this item can be paid with (None = any the shop offers)
        "pay_channels": p.pay_channels,
    }


def product_view(
    p: Product, lang: str, stock: int | None, tenant_settings: dict[str, Any] | None = None
) -> dict[str, Any]:
    out = product_summary(p, lang, stock, tenant_settings)
    description = pick(p.description_i18n, lang)
    html = pick(p.description_html_i18n, lang)
    out.update(
        description=description,
        # markdown rendered at write time; rendered on the fly for rows not yet backfilled
        description_html=html or (render(description) if description else ""),
        images=list(p.images),
        status=p.status,
        delivery_format=localized_format(p, lang),
        delivery_separator=p.delivery_separator,
        redeem_url=p.redeem_url,
        usage_html=pick(p.usage_html_i18n, lang),
    )
    return out


def split_labels(fmt: str | None, sep: str | None) -> list[str]:
    if not fmt:
        return []
    return [part.strip() for part in fmt.split(sep or "----")]


def localized_format(p: Product, lang: str) -> str | None:
    """The delivery labels in the buyer's language (ADR-061): that locale's own labels, else
    ``delivery_format`` (any language: every product before ADR-061 has only that), else
    whichever locale is set."""
    own = (p.delivery_format_i18n or {}).get(lang)
    return own or p.delivery_format or pick(p.delivery_format_i18n, lang) or None


def format_labels(p: Product | None, lang: str) -> list[str]:
    if p is None:
        return []
    return split_labels(localized_format(p, lang), p.delivery_separator)


def delivery_info(p: Product | None, lang: str) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "format_labels": format_labels(p, lang),
        "separator": p.delivery_separator,
        "redeem_url": p.redeem_url,
        "usage_html": pick(p.usage_html_i18n, lang),
    }


def admin_product_view(p: Product, stock: int | None) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "cover": p.images[0] if p.images else None,
        "price": fmt(p.price_minor),
        "currency": p.currency,
        "delivery_mode": p.delivery_mode,
        "stock": p.manual_stock
        if p.delivery_mode == "manual"
        else (stock if p.delivery_mode in STOCKED_MODES else None),
        "manual_stock": p.manual_stock,
        "category": p.category,
        "sold": p.sold,
        "images": list(p.images),
        "status": p.status,
        "title_i18n": {"en": p.title_i18n.get("en", ""), "zh-CN": p.title_i18n.get("zh-CN", "")},
        "description_i18n": {
            "en": p.description_i18n.get("en", ""),
            "zh-CN": p.description_i18n.get("zh-CN", ""),
        },
        "floor_price": fmt(p.floor_price_minor),
        "created_at": iso(p.created_at),
        "delivery_format": p.delivery_format,
        "delivery_format_i18n": {
            "en": (p.delivery_format_i18n or {}).get("en", ""),
            "zh-CN": (p.delivery_format_i18n or {}).get("zh-CN", ""),
        },
        "delivery_separator": p.delivery_separator,
        "redeem_url": p.redeem_url,
        "usage_i18n": {"en": p.usage_i18n.get("en", ""), "zh-CN": p.usage_i18n.get("zh-CN", "")},
        "after_sales_hours": p.after_sales_hours,
        "after_sales_months": p.after_sales_months,
        "subscription": p.subscription,
        "group_sort": p.group_sort,
        "pinned": p.pinned_at is not None,
        "buyer_input": admin_config(p.buyer_input),
        # v5, staff-only: never part of buyer payloads
        "delivery_eta_hours": p.delivery_eta_hours,
        "cost_minor": p.cost_minor,
        "source_url": p.source_url,
        "archived_at": iso(p.archived_at),
        "preorder": p.preorder,
        "pay_channels": p.pay_channels,  # None = every enabled channel (ADR-063)
    }


def product_card_payload(p: Product, lang: str) -> dict[str, Any]:
    return {
        "product_id": str(p.id),
        "title": pick(p.title_i18n, lang),
        "cover": p.images[0] if p.images else None,
        "price": fmt(p.price_minor),
        "currency": p.currency,
    }


def order_card_payload(o: Order) -> dict[str, Any]:
    return {
        "order_id": str(o.id),
        "title": o.title,
        "amount": fmt(o.amount_minor),
        "currency": o.currency,
        "status": o.status,
    }


def after_sales_view(
    t: AfterSales, attachments: list[Attachment] | None = None, order_no: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(t.id),
        "order_id": str(t.order_id),
        "reason": t.reason,
        "description": t.description,
        "attachments": [attachment_view(a) for a in (attachments or [])],
        "status": t.status,
        "resolution_note": t.resolution_note,
        "created_at": iso(t.created_at),
        "updated_at": iso(t.updated_at),
        "resolved_at": iso(t.resolved_at),
    }
    if order_no is not None:
        out["order_no"] = order_no
    return out


def order_view(
    o: Order,
    *,
    viewer_is_owner: bool,
    attachment: Attachment | None = None,
    product: Product | None = None,
    ticket: dict[str, Any] | None = None,
    lang: str = "en",
    viewer_is_staff: bool = False,
    checkout_no: str | None = None,
    reseller: tuple[str, str] | None = None,  # (slug, store_name) of the storefront
    promo_code: str | None = None,
    manual_eta_default: int = 24,
    channel_totals: dict[str, dict[str, Any]] | None = None,
    refund_reference: str | None = None,
) -> dict[str, Any]:
    manual = None
    eta = deadline = None
    if o.delivery_mode == "manual":  # the manual-delivery promise (review-v5 §11)
        # a pre-order promises its window's end (snapshot at purchase, U10)
        eta = (
            preorder_svc.eta_hours(o)
            or (product.delivery_eta_hours if product else None)
            or manual_eta_default
        )
        if o.paid_at is not None:
            deadline = iso(o.paid_at + timedelta(hours=eta))
    if o.delivery_mode == "manual" and (o.manual_delivery_text or attachment is not None):
        manual = {"text": o.manual_delivery_text, "attachment": attachment_view(attachment)}
    return {
        "id": str(o.id),
        "order_no": o.order_no,
        "title": o.title,
        "product_id": str(o.product_id) if o.product_id else None,
        "variant_id": str(o.variant_id) if o.variant_id else None,
        "variant_name": o.variant_name,
        "quote_id": str(o.quote_id) if o.quote_id else None,
        "qty": o.qty,
        "amount": fmt(o.amount_minor),
        "subtotal": fmt(o.subtotal_minor),
        "kind": o.kind,
        "discount": fmt(o.discount_minor),
        "discount_minor": o.discount_minor,
        "promo_code": promo_code if (viewer_is_owner or viewer_is_staff) else None,
        # buyer view: store name only; staff also get the slug (reseller internals stay hidden)
        "reseller": (
            None
            if reseller is None
            else {"store_name": reseller[1], **({"slug": reseller[0]} if viewer_is_staff else {})}
        ),
        "fee": fmt(o.fee_minor),
        "fee_rate": fee_rate(o.fee_permille),
        # server-computed {channel_id: {fee, fee_rate, amount}} for the enabled channels
        # (pending orders only): the client renders these, it never computes money
        "channel_totals": channel_totals if o.status == "pending_payment" else None,
        "checkout_no": checkout_no,
        # the buyer's order information (may hold a session token): owner and staff only
        "buyer_input": o.buyer_input if (viewer_is_owner or viewer_is_staff) else None,
        # Current server schema remains available even when the product is unpublished.
        "input_config": public_config(product.buyer_input if product else None, lang)
        if (viewer_is_owner or viewer_is_staff)
        else None,
        "can_edit_input": bool(
            viewer_is_owner
            and o.status in ("pending_payment", "paid")
            and product
            and product.buyer_input
            and product.buyer_input.get("enabled")
        ),
        "cancel_reason": o.cancel_reason,
        "currency": o.currency,
        "status": o.status,
        "delivery_mode": o.delivery_mode,
        "delivery_eta_hours": eta,
        "delivery_deadline": deadline,
        "preorder": preorder_svc.order_view(o),
        # owner 2026-11-22: an upgrade of the buyer's running plan: what was credited
        "upgrade": _upgrade_view(o),
        # v8 A.4: from this moment a paid, undelivered goods order may be escalated by the buyer
        "not_received_from": iso(
            o.paid_at + timedelta(hours=eta if o.delivery_mode == "manual" else 1)
        )
        if o.paid_at is not None
        and o.kind == "goods"
        and o.status in ("paid", "manual_review")
        and (o.delivery_mode != "manual" or eta is not None)
        else None,
        # v8 B: what staff confirmed when they marked the money as returned
        "refund_reference": refund_reference if o.status == "refunded" else None,
        "channel": o.channel,
        "created_at": iso(o.created_at),
        "paid_at": iso(o.paid_at),
        "delivered_at": iso(o.delivered_at),
        "expires_at": iso(o.expires_at),
        "version": o.version,
        "after_sales_until": iso(o.after_sales_until),
        "auto_confirm_at": iso(o.auto_confirm_at),
        "after_sales": ticket,
        "service": None,  # filled by the buyer order endpoints (never the delivery worker)
        "delivery_info": delivery_info(product, lang),
        "manual_delivery": manual,
        "can_reveal": bool(
            viewer_is_owner
            and o.delivery_mode in CODE_MODES
            and o.delivery_mode != "upstream_vcc"  # owner decision 2026-11-17: never shown
            and o.status in REVEALABLE
        ),
    }


SYSTEM_NAME = "System"


def message_view(
    m: Message,
    *,
    sender_name: str | None,
    sender_avatar: str | None = None,
    sender_preset: str | None = None,
    attachment: Attachment | None = None,
    payload_overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if (m.payload is not None and m.payload.get("redacted")) or (
        m.type == "text" and (m.client_msg_id or "").startswith("order-input:")
    ):
        # the author deleted their account: keep the row (ordering, type) but no content
        return {
            "id": m.id,
            "conversation_id": str(m.conversation_id),
            "client_msg_id": m.client_msg_id,
            "sender": {
                "id": str(m.sender_id) if m.sender_id else None,
                "role": m.sender_role,
                "display_name": sender_name or SYSTEM_NAME,
                "avatar_url": None,
                "avatar_preset": None,
            },
            "type": m.type,
            "text": None,
            "attachment": None,
            "payload": {
                "redacted": True,
                **({"recalled": True} if (m.payload or {}).get("recalled") else {}),
            },
            "created_at": iso(m.created_at),
        }
    payload = dict(m.payload) if m.payload is not None else None
    if payload is not None:
        # previous texts stay server-side (buyer and staff share this view)
        payload.pop("edit_history", None)
    if payload is not None and payload_overlay:
        payload.update(payload_overlay)
    return {
        "id": m.id,
        "conversation_id": str(m.conversation_id),
        "client_msg_id": m.client_msg_id,
        "sender": {
            "id": str(m.sender_id) if m.sender_id else None,
            "role": m.sender_role,
            "display_name": sender_name or SYSTEM_NAME,
            "avatar_url": sender_avatar,
            "avatar_preset": sender_preset,
        },
        "type": m.type,
        "text": m.text,
        "attachment": attachment_view(attachment),
        "payload": payload,
        "created_at": iso(m.created_at),
    }


def _upgrade_view(o: Any) -> dict[str, Any] | None:
    up = (o.terms or {}).get("upgrade") if isinstance(o.terms, dict) else None
    if not isinstance(up, dict) or not isinstance(up.get("credit_minor"), int):
        return None
    return {
        "from_plan": str(up.get("from_plan") or "")[:40],
        "credit": fmt(up["credit_minor"]),
        "list_price": fmt(int(up.get("list_minor") or 0)),
    }
