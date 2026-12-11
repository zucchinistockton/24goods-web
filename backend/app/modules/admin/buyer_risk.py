"""Buyer risk panel for the staff inbox (issue #133 §6, ADR-065).

Built only from data we already store: the account row, the buyer's orders, and the addresses the
buyer's own actions were logged from (``audit_log.ip``, ``operation_events.ip``, last 30 days).
Nothing new is collected and no third-party IP intelligence is called.

Privacy: full addresses are for admins only (as in the audit log). Other staff see a masked
address (IPv4 /24, IPv6 /48) with the same counts, which is enough to spot shared networks.
"""

from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.core.suspend import is_suspended
from app.models import AuditLog, BlockedIP, OperationEvent, Order, User
from app.modules.common.views import iso

WINDOW_DAYS = 30
MAX_IPS = 5
MAX_PAIRS = 500  # (address, other account) pairs read per table: bounds the "shared" query


def mask(ip: str) -> str:
    """``203.0.113.7`` -> ``203.0.113.*``; IPv6 -> its /48 + ``::*``."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "*"
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.version == 4:
        return ".".join(str(addr).split(".")[:3]) + ".*"
    net = ipaddress.ip_network(f"{addr}/48", strict=False)
    return f"{net.network_address}*"


async def _order_stats(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    paid = and_(Order.paid_at.is_not(None), Order.status != "refunded")
    row = (
        await db.execute(
            select(
                func.count().filter(paid),
                func.count().filter(Order.status == "pending_payment"),
                func.count().filter(
                    Order.status.in_(("expired", "cancelled")), Order.paid_at.is_(None)
                ),
                func.count().filter(Order.status == "manual_review"),
                func.count().filter(Order.status == "refunded"),
            ).where(Order.tenant_id == tenant_id, Order.buyer_id == user_id)
        )
    ).one()
    totals = (
        await db.execute(
            select(Order.currency, func.coalesce(func.sum(Order.amount_minor), 0))
            .where(Order.tenant_id == tenant_id, Order.buyer_id == user_id, paid)
            .group_by(Order.currency)
        )
    ).all()
    return {
        "paid": row[0],
        "pending": row[1],
        "unpaid_closed": row[2],
        "manual_review": row[3],
        "refunded": row[4],
        "paid_minor": {cur: int(total) for cur, total in totals},
    }


async def _addresses(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, since: datetime
) -> list[tuple[str, datetime, int]]:
    """(address, last seen, events) of the buyer's own logged actions, newest first."""
    seen: dict[str, tuple[datetime, int]] = {}
    for ip_col, at_col, actor_col, tid_col in (
        (AuditLog.ip, AuditLog.created_at, AuditLog.actor_id, AuditLog.tenant_id),
        (
            OperationEvent.ip,
            OperationEvent.occurred_at,
            OperationEvent.actor_id,
            OperationEvent.tenant_id,
        ),
    ):
        rows = await db.execute(
            select(ip_col, func.max(at_col), func.count())
            .where(tid_col == tenant_id, actor_col == user_id, ip_col.is_not(None), at_col >= since)
            .group_by(ip_col)
        )
        for ip, last, n in rows.all():
            prev = seen.get(ip)
            seen[ip] = (max(last, prev[0]), n + prev[1]) if prev else (last, n)
    ordered = sorted(seen.items(), key=lambda kv: kv[1][0], reverse=True)[:MAX_IPS]
    return [(ip, last, n) for ip, (last, n) in ordered]


async def _shared(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, ips: list[str], since: datetime
) -> dict[str, int]:
    """How many OTHER buyer accounts acted from each address in the window."""
    others: dict[str, set[uuid.UUID]] = {ip: set() for ip in ips}
    if not ips:
        return {}
    for ip_col, at_col, actor_col, tid_col in (
        (AuditLog.ip, AuditLog.created_at, AuditLog.actor_id, AuditLog.tenant_id),
        (
            OperationEvent.ip,
            OperationEvent.occurred_at,
            OperationEvent.actor_id,
            OperationEvent.tenant_id,
        ),
    ):
        rows = await db.execute(
            select(ip_col, actor_col)
            .join(User, and_(User.id == actor_col, User.tenant_id == tenant_id))
            .where(
                tid_col == tenant_id,
                ip_col.in_(ips),
                actor_col != user_id,
                User.role == "buyer",
                at_col >= since,
            )
            .distinct()
            .limit(MAX_PAIRS)
        )
        for ip, actor in rows.all():
            others[ip].add(actor)
    return {ip: len(s) for ip, s in others.items()}


async def _blocked(db: AsyncSession, tenant_id: uuid.UUID, ips: list[str]) -> set[str]:
    if not ips:
        return set()
    now = datetime.now(timezone.utc)
    cidrs = await db.scalars(
        select(BlockedIP.cidr).where(
            BlockedIP.tenant_id == tenant_id,
            or_(BlockedIP.expires_at.is_(None), BlockedIP.expires_at > now),
        )
    )
    nets = []
    for c in cidrs:
        try:
            nets.append(ipaddress.ip_network(c, strict=False))
        except ValueError:
            continue
    out = set()
    for ip in ips:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if any(addr.version == n.version and addr in n for n in nets):
            out.add(ip)
    return out


async def profile(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, *, full_ips: bool
) -> dict[str, Any]:
    u = await db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    if u is None or u.role != "buyer":
        raise NotFound("Buyer not found")
    since = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
    addrs = await _addresses(db, tenant_id, u.id, since)
    ips = [ip for ip, _l, _n in addrs]
    shared = await _shared(db, tenant_id, u.id, ips, since)
    blocked = await _blocked(db, tenant_id, ips)
    ua = await db.scalar(
        select(OperationEvent.user_agent)
        .where(
            OperationEvent.tenant_id == tenant_id,
            OperationEvent.actor_id == u.id,
            OperationEvent.user_agent.is_not(None),
        )
        .order_by(OperationEvent.occurred_at.desc())
        .limit(1)
    )
    suspended = is_suspended(u)
    return {
        "user": {
            "id": str(u.id),
            "display_name": u.display_name,
            "is_instant": u.is_instant,
            "email_verified": u.email_verified,
            "created_at": iso(u.created_at),
            "last_login_at": iso(u.last_login_at),
            "status": "suspended" if suspended else "active",
            "suspended_until": iso(u.suspended_until) if suspended else None,
        },
        "orders": await _order_stats(db, tenant_id, u.id),
        "window_days": WINDOW_DAYS,
        "addresses": [
            {
                "ip": ip if full_ips else None,
                "masked": mask(ip),
                "last_seen": iso(last),
                "events": n,
                "other_accounts": shared.get(ip, 0),
                "blocked": ip in blocked,
            }
            for ip, last, n in addrs
        ],
        "user_agent": ua,
    }
