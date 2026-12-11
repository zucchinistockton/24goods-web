"""Issue #133 §6 / ADR-065: the inbox buyer-risk panel.

Built from stored data only (account, orders, the buyer's own logged addresses). Full addresses are
admin-only, other staff get them masked; another shop's buyer is never visible.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.models import AuditLog, OperationEvent
from app.modules.admin.buyer_risk import mask
from tests.helpers import buy

API = "/api/v1/admin/users/{}/risk"


async def _seen(
    env, user, ip: str, *, days_ago: float = 0, op: bool = False, ua: str | None = None
):
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    async with env.owner_session(user.tenant_id) as db:
        if op:
            db.add(
                OperationEvent(
                    tenant_id=user.tenant_id,
                    family="login",
                    action="auth.login",
                    outcome="success",
                    reason="ok",
                    severity="info",
                    environment="test",
                    actor_id=user.id,
                    ip=ip,
                    user_agent=ua,
                    detail={},
                    occurred_at=at,
                )
            )
        else:
            db.add(
                AuditLog(
                    tenant_id=user.tenant_id,
                    actor_id=user.id,
                    actor_role=user.role,
                    action="test.seen",
                    ip=ip,
                    created_at=at,
                )
            )
        await db.commit()


def test_mask_keeps_the_network_only():
    assert mask("203.0.113.7") == "203.0.113.*"
    assert mask("::ffff:203.0.113.7") == "203.0.113.*"
    assert mask("2001:db8:1234:5678::1") == "2001:db8:1234::*"
    assert mask("not-an-ip") == "*"


async def test_admin_sees_account_orders_and_recent_addresses(env):
    admin, _ = await env.login("admin")
    buyer, b = await env.login("buyer")
    _other, o = await env.login("buyer")
    p = await env.product(mode="manual", price=1000, floor=100)
    await buy(buyer, p)  # one unpaid order
    await _seen(env, b, "203.0.113.7", days_ago=1)
    await _seen(env, b, "203.0.113.7", days_ago=2, op=True, ua="Mozilla/5.0 (iPhone)")
    await _seen(env, b, "198.51.100.20", days_ago=3)
    await _seen(env, b, "192.0.2.1", days_ago=40)  # outside the 30-day window
    await _seen(env, o, "203.0.113.7", days_ago=1)  # another buyer on the same address
    _staff, s = await env.login("agent")
    await _seen(env, s, "198.51.100.20")  # staff on that address are not counted
    r = await admin.get(API.format(b.id))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user"]["id"] == str(b.id) and d["user"]["status"] == "active"
    assert d["orders"]["pending"] == 1 and d["orders"]["paid"] == 0
    assert d["window_days"] == 30
    addrs = {a["ip"]: a for a in d["addresses"]}
    # 127.0.0.1: the test client's own buy (order.created); 192.0.2.1 is outside the window
    assert set(addrs) == {"127.0.0.1", "203.0.113.7", "198.51.100.20"}
    seen = [a["last_seen"] for a in d["addresses"]]
    assert seen == sorted(seen, reverse=True)  # newest first
    assert addrs["203.0.113.7"]["events"] == 2 and addrs["203.0.113.7"]["other_accounts"] == 1
    assert addrs["198.51.100.20"]["other_accounts"] == 0
    assert d["user_agent"] == "Mozilla/5.0 (iPhone)"


async def test_other_staff_get_masked_addresses_and_blocks_show(env):
    admin, _ = await env.login("admin")
    _buyer, b = await env.login("buyer")
    await _seen(env, b, "203.0.113.7")
    r = await admin.post("/api/v1/admin/blocked-ips", json={"cidr": "203.0.113.0/24", "note": "t"})
    assert r.status_code == 201, r.text
    agent, _ = await env.login("agent")
    r = await agent.get(API.format(b.id))
    assert r.status_code == 200, r.text
    (a,) = r.json()["addresses"]
    assert a["ip"] is None and a["masked"] == "203.0.113.*" and a["blocked"] is True
    assert "203.0.113.7" not in r.text


async def test_paid_and_closed_orders_are_counted(env):
    admin, _ = await env.login("admin")
    buyer, b = await env.login("buyer")
    p = await env.product(mode="manual", price=1000, floor=100)
    o1 = await buy(buyer, p)
    o2 = await buy(buyer, p)
    async with env.owner_session() as db:
        await db.execute(
            text("UPDATE orders SET status='paid', paid_at=now() WHERE id = :a"),
            {"a": o1["id"]},
        )
        await db.execute(text("UPDATE orders SET status='expired' WHERE id = :b"), {"b": o2["id"]})
        await db.commit()
    d = (await admin.get(API.format(b.id))).json()
    assert d["orders"]["paid"] == 1 and d["orders"]["unpaid_closed"] == 1
    assert d["orders"]["pending"] == 0
    assert d["orders"]["paid_minor"] == {"CNY": int(o1["amount"].replace(".", ""))}


async def test_buyers_staff_and_other_shops_are_refused(env):
    admin, _ = await env.login("admin")
    buyer, b = await env.login("buyer")
    # a buyer cannot read anyone's panel, their own included
    assert (await buyer.get(API.format(b.id))).status_code == 403
    # staff accounts are not buyers: no panel
    _agent, a = await env.login("agent")
    assert (await admin.get(API.format(a.id))).status_code == 404
    # another shop's buyer: not found, never their data
    foreign = await env.user("buyer", tenant_id=env.other_tenant_id)
    assert (await admin.get(API.format(foreign.id))).status_code == 404
    assert (await admin.get(API.format(uuid.uuid4()))).status_code == 404
