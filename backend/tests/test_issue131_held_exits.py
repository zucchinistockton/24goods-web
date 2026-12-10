"""Issue #131 / #130: the held orders of production had no working exit but a refund.

(a) a staff price change while the buyer's QR is open asks for a confirmation first; a payment of
    the OLD price is recorded and held (``amount_changed``) and "accept the paid amount" restores
    exactly that price, books the payment ledger settle skipped and releases the order;
(b) an SMS-code order whose session failed is handed over by hand: the code is sealed, delivered
    by the worker from the hold, revealed to the buyer, and never stored, logged or audited in
    clear (AGENTS §1.1).
"""

from __future__ import annotations

import uuid

import pytest

from app.core.errors import NotFound
from app.modules.orders import admin as order_admin
from tests.helpers import buy, notify_params
from tests.test_integrity_v8 import cross_tenant
from tests.test_issue72_hold import sql
from tests.test_sms_upstream import sms_env  # noqa: F401  (fixture)

API = "/api/v1"
NOTIFY = "/api/v1/pay/notify/zpay"
HAND_CODE = "739184"


def release(client, oid: str, outcome: str, reason: str = "checked with the buyer", **extra):
    return client.post(
        f"{API}/admin/orders/{oid}/release-hold",
        json={"outcome": outcome, "reason": reason, **extra},
    )


async def _open_attempt(env, order_no: str, minutes: int) -> None:
    """A gateway-backed QR (the legacy env-key test gateway records no attempt)."""
    await sql(
        env,
        "INSERT INTO payment_attempts (tenant_id, local_ref, gateway_ref, channel, amount_minor,"
        " currency, status, data, expires_at) SELECT tenant_id, order_no, order_no || '-qr',"
        " 'zpay_alipay', amount_minor, currency, 'ready', '{}', now() + make_interval(mins => :m)"
        " FROM orders WHERE order_no = :n",
        n=order_no,
        m=minutes,
    )


async def _repriced_and_paid_old(env, gw, *, paid: str | None = None):
    """Buyer opens a QR, staff raise the price, the buyer pays the QR (the 2026-12-03 case)."""
    p = await env.product(mode="manual")
    await sql(env, "UPDATE products SET manual_stock=3 WHERE id=:p", p=p.id)
    b, _ = await env.login("buyer")
    o = await buy(b, p)
    r = await b.post(f"{API}/orders/{o['id']}/pay", json={"channel": "zpay_alipay"})
    assert r.status_code == 200, r.text
    await _open_attempt(env, o["order_no"], 10)
    old = (await b.get(f"{API}/orders/{o['id']}")).json()["amount"]
    agent, _ = await env.login("agent")
    price = f"{API}/admin/orders/{o['id']}/price"
    body = {"amount": "25.00", "reason": "bigger plan"}
    r = await agent.patch(price, json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "reprice_open_payment", r.text
    assert (await b.get(f"{API}/orders/{o['id']}")).json()["amount"] == old  # nothing changed
    r = await agent.patch(price, json={**body, "confirm_open_payment": True})
    assert r.status_code == 200, r.text
    money = paid or old
    gw.paid[o["order_no"]] = (money, "T-131")
    c = env.client(csrf=False)
    r = await c.get(NOTIFY, params=notify_params(o["order_no"], money, trade_no="T-131"))
    assert r.text == "success"
    assert (await b.get(f"{API}/orders/{o['id']}")).json()["status"] == "manual_review"
    return p, b, o, old


async def test_old_price_payment_is_accepted_at_the_paid_price(env, gw):
    p, b, o, old = await _repriced_and_paid_old(env, gw)
    admin, _ = await env.login("admin")
    staff, _ = await env.login("agent")
    detail = (await admin.get(f"{API}/admin/orders/{o['id']}")).json()
    assert detail["hold"]["reason"] == "amount_changed"
    assert detail["hold"]["actions"] == ["accept"] and detail["hold"]["paid_differs"] is True
    # the old price is below the new one: a plain accept is refused with a precise code
    r = await release(admin, o["id"], "accept")
    assert r.status_code == 409 and r.json()["error"]["code"] == "payment_below_amount", r.text
    ledger = "SELECT count(*) FROM ledger_entries WHERE order_id=:o"
    assert await env.scalar(ledger, o=o["id"]) == 0  # settle skips a mismatched amount
    with pytest.raises(NotFound):  # tenant-pinned below the HTTP layer
        await cross_tenant(
            env,
            lambda db, u: order_admin.release_hold(
                db, env.res, uuid.UUID(o["id"]), "accept", "x", u, None, accept_paid_amount=True
            ),
        )
    r = await release(admin, o["id"], "accept", accept_paid_amount=True)
    assert r.status_code == 200 and r.json()["status"] == "paid", r.text
    fresh = (await b.get(f"{API}/orders/{o['id']}")).json()
    assert fresh["amount"] == old
    # the parts add up (CHECK amount = subtotal - discount + fee) and the ledger is booked once
    assert (
        await env.scalar(
            "SELECT count(*) FROM orders WHERE id=:o AND discount_minor=0"
            " AND amount_minor = subtotal_minor + fee_minor",
            o=o["id"],
        )
        == 1
    )
    total = "SELECT sum(amount_minor) FROM ledger_entries WHERE order_id=:o"
    assert await env.scalar(total, o=o["id"]) == 0  # balanced
    assert (
        await env.scalar(
            "SELECT sum(amount_minor) FROM ledger_entries WHERE order_id=:o"
            " AND account LIKE 'gateway_clearing:%'",
            o=o["id"],
        )
        > 0
    )
    reverted = "SELECT count(*) FROM audit_log WHERE action='order.price_reverted'"
    assert await env.scalar(reverted) == 1
    assert await env.scalar("SELECT sold FROM products WHERE id=:p", p=p.id) == 1
    assert (await release(admin, o["id"], "accept", accept_paid_amount=True)).status_code == 409
    r = await staff.post(f"{API}/admin/orders/{o['id']}/deliver", json={"text": "ACCOUNT: x / y"})
    assert r.status_code == 200 and r.json()["status"] == "delivered", r.text


async def test_a_payment_matching_neither_price_is_not_reverted(env, gw):
    _p, b, o, _old = await _repriced_and_paid_old(env, gw, paid="1.00")
    admin, _ = await env.login("admin")
    before = (await b.get(f"{API}/orders/{o['id']}")).json()["amount"]
    r = await release(admin, o["id"], "accept", accept_paid_amount=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "revert_amount_mismatch", r.text
    assert (await b.get(f"{API}/orders/{o['id']}")).json()["amount"] == before
    reverted = "SELECT count(*) FROM audit_log WHERE action='order.price_reverted'"
    assert await env.scalar(reverted) == 0
    ledger = "SELECT count(*) FROM ledger_entries WHERE order_id=:o"
    assert await env.scalar(ledger, o=o["id"]) == 0


async def test_reprice_without_an_open_payment_needs_no_confirmation(env, gw):
    p = await env.product(mode="manual")
    await sql(env, "UPDATE products SET manual_stock=3 WHERE id=:p", p=p.id)
    b, _ = await env.login("buyer")
    o = await buy(b, p)
    await _open_attempt(env, o["order_no"], -1)  # an expired QR cannot be paid any more
    agent, _ = await env.login("agent")
    r = await agent.patch(
        f"{API}/admin/orders/{o['id']}/price", json={"amount": "18.00", "reason": "discount"}
    )
    assert r.status_code == 200, r.text
    q = "SELECT detail->>:k FROM audit_log WHERE action='order.price_changed' AND target=:t"
    t = f"order:{o['id']}"
    assert await env.scalar(q, k="open_payment", t=t) == "false"
    assert int(await env.scalar(q, k="old_subtotal_minor", t=t)) > 0


async def _failed_sms_hold(env, s):
    from app.procurement import sms

    await s.configure(max_attempts=1, number_wait_s=120)
    buyer, order = await s.paid()
    assert (await buyer.post(f"{API}/orders/{order['id']}/sms/number")).status_code == 200
    await s.age_numbers(125)
    assert await sms.poll_once(s.ctx) == 0  # no code arrived
    assert await sms.expire_sessions(s.ctx) == 1
    assert await env.drain() >= 1  # procure.failed -> manual_review (procurement_failed)
    assert (await buyer.get(f"{API}/orders/{order['id']}")).json()["status"] == "manual_review"
    return buyer, order


async def test_failed_sms_session_is_handed_over_by_hand(env, sms_env):  # noqa: F811
    s = sms_env
    buyer, order = await _failed_sms_hold(env, s)
    oid = order["id"]
    detail = (await s.admin.get(f"{API}/admin/orders/{oid}")).json()
    assert detail["hold"]["reason"] == "procurement_failed"
    assert detail["hold"]["actions"] == ["deliver"]
    r = await release(s.admin, oid, "accept")
    assert r.status_code == 409 and r.json()["error"]["code"] == "sms_hold_deliver_or_refund"
    agent, _ = await env.login("agent")
    assert (await release(agent, oid, "deliver", text=HAND_CODE)).status_code == 403  # admin only
    r = await release(s.admin, oid, "deliver", text="12")
    assert r.status_code == 422 and r.json()["error"]["code"] == "bad_code", r.text
    with pytest.raises(NotFound):
        await cross_tenant(
            env,
            lambda db, u: order_admin.release_hold(
                db, env.res, uuid.UUID(oid), "deliver", "x", u, None, text=HAND_CODE
            ),
        )
    r = await release(s.admin, oid, "deliver", text=HAND_CODE)
    assert r.status_code == 200, r.text
    r = await release(s.admin, oid, "deliver", text="111111")  # never a second code
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_fulfilled", r.text
    assert await env.drain() >= 1  # procure.fulfilled -> delivered from the hold
    assert (await buyer.get(f"{API}/orders/{oid}")).json()["status"] == "delivered"
    view = (await buyer.get(f"{API}/orders/{oid}/sms")).json()
    assert view["state"] == "delivered"  # the panel reveals the code instead of "refund coming"
    cards = (await buyer.post(f"{API}/orders/{oid}/reveal")).json()["cards"]
    assert cards[0]["code"] == HAND_CODE
    assert (
        await env.scalar(
            "SELECT detail->>'outcome' FROM audit_log WHERE action='order.hold_released'"
            " AND target=:t",
            t=f"order:{oid}",
        )
        == "deliver"
    )
    for q in (
        "SELECT count(*) FROM audit_log WHERE row_to_json(audit_log)::text LIKE :c",
        "SELECT count(*) FROM outbox WHERE payload::text LIKE :c",
        "SELECT count(*) FROM orders WHERE row_to_json(orders)::text LIKE :c",
        "SELECT count(*) FROM order_events WHERE row_to_json(order_events)::text LIKE :c",
    ):
        assert await env.scalar(q, c=f"%{HAND_CODE}%") == 0, q


async def test_open_sms_session_cannot_be_handed_over(env, sms_env):  # noqa: F811
    s = sms_env
    _buyer, order = await s.paid()  # session ready, order paid (not held)
    r = await release(s.admin, order["id"], "deliver", text=HAND_CODE)
    assert r.status_code == 409, r.text
    cards = "SELECT count(*) FROM card_stock WHERE order_id=:o"
    assert await env.scalar(cards, o=order["id"]) == 0
