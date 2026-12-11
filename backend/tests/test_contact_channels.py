"""Fallback contact channels (owner 2026-12-11).

The shop publishes a short list of other platforms. Two switches decide where buyers see it:
pre-sales (the chat) and on failure (the thread + the order page). The risky parts are the URL
(it becomes a link in a buyer's browser) and the gating (nothing public until a use is on).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select, text

from app.core.settings_v5 import MAX_CONTACTS, section
from app.models import Order
from app.modules.content import contacts
from tests.helpers import open_conversation, simulate_gateway_payment

API = "/api/v1"

CHANNELS = [
    {
        "kind": "telegram",
        "label": "",
        "value": "@kesiv_support",
        "url": "https://t.me/kesiv_support",
    },
    {"kind": "wechat", "label": "WeChat (CS)", "value": "kesiv-cs", "url": ""},
]


async def set_contacts(admin, **over) -> dict:
    body = {
        "presales_enabled": True,
        "on_failure_enabled": True,
        "items": CHANNELS,
        **over,
    }
    r = await admin.put(f"{API}/admin/site", json={"contacts": body})
    assert r.status_code == 200, r.text
    return r.json()["contacts"]


def test_the_normalizer_never_lets_a_hostile_link_through() -> None:
    raw = {
        "contacts": {
            "items": [
                {"kind": "nope", "value": "x"},  # unknown kind -> other
                {"kind": "telegram", "value": " @a ", "url": "javascript:alert(1)"},
                {"kind": "telegram", "value": "", "url": "http://insecure.example"},  # -> skipped
                {"kind": "email", "value": "a" * 200},  # clipped
                "not a dict",
                *[{"kind": "qq", "value": str(i)} for i in range(10)],
            ]
        }
    }
    items = section(raw, "contacts")["items"]
    assert len(items) == MAX_CONTACTS  # the cap bounds what one PUT can store
    assert items[0] == {"kind": "other", "label": "", "value": "x", "url": ""}
    assert items[1] == {"kind": "telegram", "label": "", "value": "@a", "url": ""}
    assert items[2]["value"] == "a" * 120 and items[2]["kind"] == "email"
    assert all(i["url"] == "" or i["url"].startswith("https://") for i in items)
    # an absent section is complete and off
    off = section({}, "contacts")
    assert off == {
        "presales_enabled": False,
        "on_failure_enabled": False,
        "note_i18n": {},
        "items": [],
    }


def test_the_failure_message_is_written_in_the_buyer_s_language() -> None:
    ts = {"contacts": {"on_failure_enabled": True, "items": CHANNELS}}
    en = contacts.failure_text(ts, "en")
    assert en is not None
    assert en.splitlines()[0] == "You can also reach our team here:"
    # unlabelled row -> the kind's name; handle and link both shown when both are set
    assert "· Telegram: @kesiv_support (https://t.me/kesiv_support)" in en
    assert "· WeChat (CS): kesiv-cs" in en
    zh = contacts.failure_text(ts, "zh-CN")
    assert zh is not None and zh.startswith("你也可以通过以下方式联系我们：")
    assert "· 微信" not in zh and "· WeChat (CS): kesiv-cs" in zh  # the label wins over the kind
    # a custom note replaces the default
    mine = {"contacts": {**ts["contacts"], "note_i18n": {"en": "Faster here:"}}}
    assert contacts.failure_text(mine, "en").splitlines()[0] == "Faster here:"
    # off, or nothing configured: no message at all
    assert contacts.failure_text({"contacts": {"items": CHANNELS}}, "en") is None
    assert contacts.failure_text({"contacts": {"on_failure_enabled": True}}, "en") is None
    assert contacts.failure_text(None, "en") is None


async def test_the_public_site_withholds_the_list_until_a_use_is_on(env):
    buyer, _ = await env.login("buyer")
    assert (await buyer.get(f"{API}/site")).json()["contacts"] == {
        "presales": False,
        "on_failure": False,
        "note": "",
        "items": [],
    }
    admin, _ = await env.login("admin")
    stored = await set_contacts(admin, presales_enabled=False, on_failure_enabled=False)
    assert len(stored["items"]) == 2  # saved for later...
    assert (await buyer.get(f"{API}/site")).json()["contacts"]["items"] == []  # ...but not public

    await set_contacts(admin)
    pub = (await buyer.get(f"{API}/site")).json()["contacts"]
    assert pub["presales"] is True and pub["on_failure"] is True
    assert pub["note"] == "You can also reach our team here:"
    assert [i["name"] for i in pub["items"]] == ["Telegram", "WeChat (CS)"]
    assert pub["items"][0]["url"] == "https://t.me/kesiv_support"
    zh = (await buyer.get(f"{API}/site", params={"lang": "zh-CN"})).json()["contacts"]
    assert zh["note"] == "你也可以通过以下方式联系我们："
    # an unlabelled row is named by its kind, in the reader's language
    assert [i["name"] for i in zh["items"]] == ["Telegram", "WeChat (CS)"]


async def test_bad_channels_are_refused_and_only_an_admin_may_write(env):
    admin, _ = await env.login("admin")
    for items in (
        [{"kind": "sms", "value": "x"}],  # unknown platform
        [{"kind": "telegram", "value": "x", "url": "http://x.example"}],  # not https
        [{"kind": "telegram", "value": "x", "url": "javascript:alert(1)"}],
        [{"kind": "telegram"}],  # neither handle nor link
        [{"kind": "qq", "value": str(i)} for i in range(MAX_CONTACTS + 1)],
    ):
        r = await admin.put(f"{API}/admin/site", json={"contacts": {"items": items}})
        assert r.status_code == 422, items
    assert await env.scalar("SELECT settings->'contacts' FROM tenants LIMIT 1") is None
    agent, _ = await env.login("agent")
    r = await agent.put(f"{API}/admin/site", json={"contacts": {"presales_enabled": True}})
    assert r.status_code == 403


async def test_a_failed_placement_offers_the_other_channels_once(env):
    """The owner's case: the thread was the buyer's only channel while an order sat in review."""
    admin, _ = await env.login("admin")
    await set_contacts(admin)
    product = await env.product(mode="auto_card")
    await env.import_codes(product, ["ONLY-ONE-CODE"])
    buyer, _ = await env.login("buyer")
    conv = await open_conversation(buyer)
    order = (
        await buyer.post(f"{API}/orders", json={"product_id": str(product.id), "qty": 1})
    ).json()
    url = (
        await buyer.post(f"{API}/orders/{order['id']}/pay", json={"channel": "zpay_alipay"})
    ).json()
    await simulate_gateway_payment(env, url["pay_url"])
    async with env.owner_session() as db:  # the stock disappears after payment
        await db.execute(text("UPDATE card_stock SET status='void'"))
        await db.commit()
    assert await env.drain() == 1
    assert (await buyer.get(f"{API}/orders/{order['id']}")).json()["status"] == "manual_review"

    msgs = (await buyer.get(f"{API}/conversations/{conv['id']}/messages")).json()
    notes = [m for m in msgs if (m["payload"] or {}).get("event") == "contact_channels"]
    assert len(notes) == 1, [m["payload"] for m in msgs]
    assert notes[0]["payload"]["order_id"] == order["id"]
    assert "@kesiv_support" in notes[0]["text"] and "kesiv-cs" in notes[0]["text"]
    # the buyer still gets the plain "under review" line as well
    assert any((m["payload"] or {}).get("event") == "manual_review" for m in msgs)

    # a retried job fails the same way: the list is not repeated
    from app.delivery.worker import _contact_fallback

    async with env.api_session() as db:
        row = await db.scalar(select(Order).where(Order.id == uuid.UUID(order["id"])))
        assert await _contact_fallback(db, row) is None


async def test_nothing_is_posted_while_the_failure_use_is_off(env):
    admin, _ = await env.login("admin")
    await set_contacts(admin, on_failure_enabled=False)  # pre-sales only
    product = await env.product(mode="auto_card")
    await env.import_codes(product, ["ONLY-ONE-CODE"])
    buyer, _ = await env.login("buyer")
    conv = await open_conversation(buyer)
    order = (
        await buyer.post(f"{API}/orders", json={"product_id": str(product.id), "qty": 1})
    ).json()
    url = (
        await buyer.post(f"{API}/orders/{order['id']}/pay", json={"channel": "zpay_alipay"})
    ).json()
    await simulate_gateway_payment(env, url["pay_url"])
    async with env.owner_session() as db:
        await db.execute(text("UPDATE card_stock SET status='void'"))
        await db.commit()
    assert await env.drain() == 1
    msgs = (await buyer.get(f"{API}/conversations/{conv['id']}/messages")).json()
    assert not [m for m in msgs if (m["payload"] or {}).get("event") == "contact_channels"]
