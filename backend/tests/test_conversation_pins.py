"""Conversation pins: "keep this thread at the top of MY list" (owner 2026-12-11).

An automatic order notification bumps ``updated_at``, which was burying live customer-service
threads. A pin is per viewer, so what matters is: it outranks activity, it is invisible to
everybody else, and it cannot be used to touch a thread the viewer may not read.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from app.models import Conversation
from app.modules.chat import service as chat_service
from tests.helpers import open_conversation

API = "/api/v1"


async def say(client, conv, key: str, body: str = "hello"):
    r = await client.post(
        f"{API}/conversations/{conv['id']}/messages",
        json={"client_msg_id": key, "type": "text", "text": body},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def staff_list(agent) -> list[dict]:
    r = await agent.get(f"{API}/admin/conversations", params={"page_size": 50})
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def buyer_list(buyer) -> list[dict]:
    r = await buyer.get(f"{API}/conversations")
    assert r.status_code == 200, r.text
    return r.json()


def ids(items: list[dict]) -> list[str]:
    return [c["id"] for c in items]


async def test_a_staff_pin_outranks_activity_and_is_that_agent_s_alone(env):
    b1, _ = await env.login("buyer", email="follow-up@example.com")
    b2, _ = await env.login("buyer", email="noisy@example.com")
    care = await open_conversation(b1)  # the after-sales thread we must not lose
    noise = await open_conversation(b2)
    await say(b2, noise, "n1")  # newest activity: it leads the inbox
    agent, _ = await env.login("agent")
    other, _ = await env.login("agent", email="agent2@example.com")
    assert ids(await staff_list(agent)) == [noise["id"], care["id"]]

    r = await agent.put(f"{API}/admin/conversations/{care['id']}/pin")
    assert r.status_code == 200, r.text
    assert r.json()["pinned"] is True
    assert ids(await staff_list(agent)) == [care["id"], noise["id"]]

    # the whole point: new traffic in the other thread no longer pushes the pinned one down
    await say(b2, noise, "n2")
    assert ids(await staff_list(agent)) == [care["id"], noise["id"]]
    # ...and the pin still reflects activity for everything that is not pinned
    assert (await staff_list(agent))[1]["last_message"]["client_msg_id"] == "n2"

    # another agent's inbox is untouched, and nobody else learns about the pin
    assert ids(await staff_list(other)) == [noise["id"], care["id"]]
    assert [c["pinned"] for c in await staff_list(other)] == [False, False]
    assert [c["pinned"] for c in await buyer_list(b1)] == [False]

    # idempotent both ways
    assert (await agent.put(f"{API}/admin/conversations/{care['id']}/pin")).json()["pinned"] is True
    assert await env.scalar("SELECT count(*) FROM conversation_pins") == 1
    r = await agent.delete(f"{API}/admin/conversations/{care['id']}/pin")
    assert r.status_code == 200 and r.json()["pinned"] is False
    assert (await agent.delete(f"{API}/admin/conversations/{care['id']}/pin")).status_code == 200
    assert ids(await staff_list(agent)) == [noise["id"], care["id"]]


async def test_a_buyer_pins_their_own_list_and_staff_do_not_see_it(env):
    buyer, _ = await env.login("buyer")
    agent, _ = await env.login("agent")
    old = await open_conversation(buyer)
    # a buyer has at most one OPEN thread, so close this one to get a second row in the list
    assert (await agent.post(f"{API}/admin/conversations/{old['id']}/close")).status_code == 200
    fresh = await open_conversation(buyer)
    await say(buyer, fresh, "b1")
    assert ids(await buyer_list(buyer)) == [fresh["id"], old["id"]]

    r = await buyer.put(f"{API}/conversations/{old['id']}/pin")
    assert r.status_code == 200 and r.json()["pinned"] is True
    assert ids(await buyer_list(buyer)) == [old["id"], fresh["id"]]
    assert [c["pinned"] for c in await buyer_list(buyer)] == [True, False]
    # staff see their own (empty) pins, never the buyer's
    assert [c["pinned"] for c in await staff_list(agent)] == [False, False]


async def test_a_realtime_broadcast_cannot_claim_a_pin(env):
    """The conversation payload pushed over SSE goes to every staff member at once, so it says
    ``pinned: null`` — "unknown" — and the client keeps the flag it already has."""
    buyer, _ = await env.login("buyer")
    conv = await open_conversation(buyer)
    assert (await buyer.put(f"{API}/conversations/{conv['id']}/pin")).json()["pinned"] is True
    async with env.api_session() as db:
        row = await db.get(Conversation, uuid.UUID(conv["id"]))
        # no viewer_id: this is the shape `broadcast` publishes
        (view,) = await chat_service.conversation_views(db, [row], viewer="staff", lang="en")
    assert view["pinned"] is None


async def test_a_pin_cannot_reach_a_thread_the_viewer_may_not_read(env):
    buyer, _ = await env.login("buyer")
    agent, _ = await env.login("agent")
    stranger, _ = await env.login("buyer", email="stranger@example.com")
    mine = await open_conversation(buyer)
    theirs = await open_conversation(stranger)
    # another buyer's thread: 404, not 403 — no existence oracle for IDOR probes
    assert (await buyer.put(f"{API}/conversations/{theirs['id']}/pin")).status_code == 404
    # a staff route is not a buyer route
    assert (await buyer.put(f"{API}/admin/conversations/{mine['id']}/pin")).status_code == 403

    # cross-tenant (invariant 4): the id exists, but not for this tenant
    foreign = await env.user("buyer", tenant_id=env.other_tenant_id)
    async with env.owner_session(env.other_tenant_id) as db:
        far = Conversation(tenant_id=env.other_tenant_id, buyer_id=foreign.id, status="open")
        db.add(far)
        await db.commit()
        far_id = str(far.id)
    assert (await buyer.put(f"{API}/conversations/{far_id}/pin")).status_code == 404
    assert (await agent.put(f"{API}/admin/conversations/{far_id}/pin")).status_code == 404
    assert await env.scalar("SELECT count(*) FROM conversation_pins") == 0
    async with env.owner_session(env.other_tenant_id) as db:
        assert await db.scalar(text("SELECT count(*) FROM conversation_pins")) == 0


async def test_the_pin_list_is_capped(env, monkeypatch):
    monkeypatch.setattr(chat_service, "MAX_PINS", 1)
    buyer, _ = await env.login("buyer")
    agent, _ = await env.login("agent")
    first = await open_conversation(buyer)
    assert (await agent.post(f"{API}/admin/conversations/{first['id']}/close")).status_code == 200
    second = await open_conversation(buyer)
    assert (await agent.put(f"{API}/admin/conversations/{first['id']}/pin")).status_code == 200
    r = await agent.put(f"{API}/admin/conversations/{second['id']}/pin")
    assert r.status_code == 422 and r.json()["error"]["code"] == "pin_limit"
    # re-pinning what is already pinned stays fine at the cap
    assert (await agent.put(f"{API}/admin/conversations/{first['id']}/pin")).status_code == 200


@pytest.mark.parametrize("method", ["put", "delete"])
async def test_an_anonymous_caller_is_refused(env, method: str):
    buyer, _ = await env.login("buyer")
    conv = await open_conversation(buyer)
    anon = env.client("testserver")
    r = await getattr(anon, method)(f"{API}/conversations/{conv['id']}/pin")
    assert r.status_code == 401
