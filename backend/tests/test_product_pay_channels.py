"""ADR-063 (issue #132 §1): a product may narrow the shop's payment channels.

``products.pay_channels`` (NULL = every enabled channel). An order offers and accepts only its
product's channels, a cart checkout only the channels every line allows; the list is read at pay
time, so staff narrowing it also governs unpaid orders. Every payment-initiation path refuses a
channel outside the list, whatever the buyer UI showed.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.modules.orders import paychannels
from app.modules.payments.channels import (
    channel_by_id,
    entry_cfg,
    intersect,
    totals_by_channel,
)
from tests.helpers import buy
from tests.test_commerce_v4 import checkout, line
from tests.test_content import PROD
from tests.test_security_challenges_v6 import challenge, enable
from tests.test_usdt_v52 import mock, set_channels  # noqa: F401  (fixture re-export)

API = "/api/v1"
ADMIN = f"{API}/admin/products"
SHOP = {
    "payments": {
        "channels": {
            "zpay_alipay": {"surcharge_permille": 30},
            "usdt_trc20": {"enabled": True, "surcharge_permille": 0},
            "usdt_bep20": {"enabled": True, "surcharge_permille": 10},
        }
    }
}


async def _shop(env) -> None:
    await set_channels(env, SHOP["payments"]["channels"])


async def _restrict(env, product, channels: list[str] | None) -> None:
    async with env.owner_session() as db:
        await db.execute(
            text("UPDATE products SET pay_channels = :c WHERE id = :p"),
            {"c": channels, "p": str(product.id)},
        )
        await db.commit()


def _code(r) -> str:
    return r.json()["error"]["code"]


# ---------------------------------------------------------------- resolution (pure)
def test_resolution_narrows_the_enabled_channels_and_keeps_the_default_order():
    assert intersect([None, None]) is None
    assert intersect([None, ["usdt_trc20", "zpay_alipay"], ["usdt_trc20"]]) == {"usdt_trc20"}
    assert intersect([["zpay_alipay"], ["usdt_trc20"]]) == frozenset()
    # unrestricted: exactly the previous behaviour
    assert entry_cfg(SHOP).id == "zpay_alipay" and entry_cfg(SHOP).permille == 30
    assert channel_by_id(SHOP, "usdt_bep20").id == "usdt_bep20"
    # restricted: priced with the first ALLOWED enabled channel in display order (BEP20 before
    # TRC20); a refused pick falls back to it
    allow = frozenset({"usdt_trc20", "usdt_bep20"})
    assert entry_cfg(SHOP, allow).id == "usdt_bep20"
    assert channel_by_id(SHOP, "zpay_alipay", allow).id == "usdt_bep20"
    assert channel_by_id(SHOP, "usdt_trc20", allow).id == "usdt_trc20"
    assert set(totals_by_channel(SHOP, [(1000, 0)], allow)) == {"usdt_trc20", "usdt_bep20"}
    # nothing allowed is enabled (or nothing in common): the entry channel is unusable
    assert entry_cfg(SHOP, frozenset({"usdc_base"})).enabled is False
    assert entry_cfg(SHOP, frozenset()).enabled is False
    assert totals_by_channel(SHOP, [(1000, 0)], frozenset()) == {}


# ---------------------------------------------------------------- admin
async def test_staff_set_check_and_clear_the_channels_of_a_product(env):
    admin, _ = await env.login("admin")
    r = await admin.post(
        ADMIN, json={**PROD, "pay_channels": ["usdt_trc20", "zpay_alipay", "usdt_trc20"]}
    )
    assert r.status_code == 200, r.text
    p = r.json()
    # de-duplicated, in the channels' display order
    assert p["pay_channels"] == ["zpay_alipay", "usdt_trc20"]
    pub = (await env.client().get(f"{API}/products/{p['id']}")).json()
    assert pub["pay_channels"] == ["zpay_alipay", "usdt_trc20"]
    bad = await admin.patch(f"{ADMIN}/{p['id']}", json={"pay_channels": ["stripe"]})
    assert bad.status_code == 422
    r = await admin.patch(f"{ADMIN}/{p['id']}", json={"pay_channels": ["usdt_bep20"]})
    assert r.status_code == 200 and r.json()["pay_channels"] == ["usdt_bep20"]
    # an unrelated patch leaves the list alone; [] and null both mean "every enabled channel"
    r = await admin.patch(f"{ADMIN}/{p['id']}", json={"group_sort": 3})
    assert r.json()["pay_channels"] == ["usdt_bep20"]
    r = await admin.patch(f"{ADMIN}/{p['id']}", json={"pay_channels": []})
    assert r.json()["pay_channels"] is None
    await admin.patch(f"{ADMIN}/{p['id']}", json={"pay_channels": ["usdt_trc20"]})
    r = await admin.patch(f"{ADMIN}/{p['id']}", json={"pay_channels": None})
    assert r.json()["pay_channels"] is None
    # every change is in the audit trail
    audited = await env.scalar(
        "SELECT count(*) FROM audit_log WHERE action='product.updated' AND target = :t "
        "AND before->'pay_channels' = '[\"usdt_trc20\"]'::jsonb "
        "AND after->'pay_channels' = 'null'::jsonb",
        t=f"product:{p['id']}",
    )
    assert audited == 1


async def test_staff_cannot_restrict_another_shops_product(env):
    admin, _ = await env.login("admin")
    foreign = await env.product(mode="manual", price=1000, floor=100, tenant_id=env.other_tenant_id)
    r = await admin.patch(f"{ADMIN}/{foreign.id}", json={"pay_channels": ["usdt_trc20"]})
    assert r.status_code == 404
    async with env.owner_session(env.other_tenant_id) as db:
        got = await db.scalar(
            text("SELECT pay_channels FROM products WHERE id = :p"), {"p": str(foreign.id)}
        )
    assert got is None


async def test_the_database_refuses_an_empty_list(env):
    p = await env.product(mode="manual", price=1000, floor=100)
    with pytest.raises(IntegrityError):
        await _restrict(env, p, [])


# ---------------------------------------------------------------- buy now
async def test_buy_now_is_priced_with_the_first_allowed_channel_and_offers_only_those(env):
    await _shop(env)
    p = await env.product(mode="manual", price=1000, floor=100)
    await _restrict(env, p, ["usdt_trc20", "usdt_bep20"])
    buyer, _ = await env.login("buyer")
    o = await buy(buyer, p)
    assert (o["amount"], o["fee_rate"]) == ("10.10", "1%")  # usdt_bep20, not Alipay's 3%
    ct = (await buyer.get(f"{API}/orders/{o['id']}")).json()["channel_totals"]
    assert set(ct) == {"usdt_trc20", "usdt_bep20"}
    assert ct["usdt_trc20"]["amount"] == "10.00"


async def test_pay_refuses_a_channel_the_product_does_not_allow(env, mock):  # noqa: F811
    await _shop(env)
    p = await env.product(mode="manual", price=1000, floor=100)
    await _restrict(env, p, ["usdt_trc20"])
    buyer, _ = await env.login("buyer")
    o = await buy(buyer, p)
    r = await buyer.post(f"{API}/orders/{o['id']}/pay", json={"channel": "zpay_alipay"})
    assert r.status_code == 422 and _code(r) == "channel_not_allowed"
    assert r.json()["error"]["allowed"] == "usdt_trc20"
    v = (await buyer.get(f"{API}/orders/{o['id']}")).json()
    assert (v["amount"], v["channel"]) == ("10.00", None)  # untouched: no re-price, no switch
    assert (
        await env.scalar("SELECT count(*) FROM audit_log WHERE action='order.fee_recomputed'") == 0
    )
    r = await buyer.post(f"{API}/orders/{o['id']}/pay", json={"channel": "usdt_trc20"})
    assert r.status_code == 200, r.text


async def test_narrowing_a_product_also_governs_its_unpaid_orders(env, mock):  # noqa: F811
    await _shop(env)
    p = await env.product(mode="manual", price=1000, floor=100)
    buyer, _ = await env.login("buyer")
    o = await buy(buyer, p)
    assert o["amount"] == "10.30"  # bought while every channel was allowed
    await _restrict(env, p, ["usdt_trc20"])
    v = (await buyer.get(f"{API}/orders/{o['id']}")).json()
    assert set(v["channel_totals"]) == {"usdt_trc20"}
    r = await buyer.post(f"{API}/orders/{o['id']}/pay", json={"channel": "zpay_alipay"})
    assert r.status_code == 422 and _code(r) == "channel_not_allowed"
    r = await buyer.post(f"{API}/orders/{o['id']}/pay", json={"channel": "usdt_trc20"})
    assert r.status_code == 200, r.text
    v = (await buyer.get(f"{API}/orders/{o['id']}")).json()
    assert (v["amount"], v["channel"]) == ("10.00", "usdt_trc20")  # re-priced server side


async def test_a_product_whose_channels_are_all_off_cannot_be_ordered(env):
    await _shop(env)
    p = await env.product(mode="manual", price=1000, floor=100)
    await _restrict(env, p, ["usdc_base"])  # allowed, but the shop has not switched it on
    buyer, _ = await env.login("buyer")
    r = await buyer.post(f"{API}/orders", json={"product_id": str(p.id), "qty": 1})
    assert r.status_code == 503
    assert await env.scalar("SELECT count(*) FROM orders WHERE product_id = :p", p=str(p.id)) == 0


async def test_unrestricted_products_keep_every_enabled_channel(env):
    await _shop(env)
    p = await env.product(mode="manual", price=1000, floor=100)
    buyer, _ = await env.login("buyer")
    o = await buy(buyer, p)
    ct = (await buyer.get(f"{API}/orders/{o['id']}")).json()["channel_totals"]
    assert set(ct) == {"zpay_alipay", "usdt_trc20", "usdt_bep20"}
    assert (await env.client().get(f"{API}/products/{p.id}")).json()["pay_channels"] is None


# ---------------------------------------------------------------- cart
async def test_a_cart_offers_only_the_channels_every_line_allows(env):
    await _shop(env)
    free = await env.product(mode="manual", price=500, floor=100)
    crypto = await env.product(mode="manual", price=1000, floor=100)
    await _restrict(env, crypto, ["usdt_trc20", "usdt_bep20"])
    buyer, _ = await env.login("buyer")
    items = [line(free), line(crypto)]
    q = (await buyer.post(f"{API}/cart/quote", json={"items": items})).json()
    assert set(q["channel_totals"]) == {"usdt_trc20", "usdt_bep20"}
    # first allowed channel in display order (BEP20 at 1%: 0.05 + 0.10 per-line fees)
    assert q["channel"] == "usdt_bep20" and q["total"] == "15.15" and not q["channel_conflict"]
    assert [ln["pay_channels"] for ln in q["lines"]] == [None, ["usdt_trc20", "usdt_bep20"]]
    q = (
        await buyer.post(f"{API}/cart/quote", json={"items": items, "channel": "zpay_alipay"})
    ).json()
    assert q["channel"] == "usdt_bep20" and q["channel_fallback"] is True
    # checkout: a refused channel is a 422, never a silent re-price; no channel = first allowed
    r = await checkout(buyer, items, channel="zpay_alipay")
    assert r.status_code == 422 and _code(r) == "channel_not_allowed"
    r = await checkout(buyer, items)
    assert r.status_code == 200, r.text
    co = r.json()["checkout"]
    assert co["amount"] == "15.15" and set(co["channel_totals"]) == {"usdt_trc20", "usdt_bep20"}
    r = await checkout(buyer, items, channel="usdt_trc20")
    assert r.status_code == 200 and r.json()["checkout"]["amount"] == "15.00"


async def test_lines_with_no_channel_in_common_are_checked_out_separately(env):
    await _shop(env)
    a = await env.product(mode="manual", price=500, floor=100)
    b = await env.product(mode="manual", price=500, floor=100)
    await _restrict(env, a, ["zpay_alipay"])
    await _restrict(env, b, ["usdt_trc20"])
    buyer, _ = await env.login("buyer")
    items = [line(a), line(b)]
    q = (await buyer.post(f"{API}/cart/quote", json={"items": items})).json()
    assert q["channel_conflict"] is True and q["channel_totals"] == {}
    r = await checkout(buyer, items)
    assert r.status_code == 422 and _code(r) == "channel_conflict_in_cart"
    assert await env.scalar("SELECT count(*) FROM checkouts") == 0
    # each one on its own is fine
    assert (await checkout(buyer, [line(a)])).status_code == 200
    assert (await checkout(buyer, [line(b)])).status_code == 200


async def test_checkout_pay_checks_the_members_current_channels(env, mock):  # noqa: F811
    await _shop(env)
    a = await env.product(mode="manual", price=500, floor=100)
    b = await env.product(mode="manual", price=500, floor=100)
    buyer, _ = await env.login("buyer")
    r = await checkout(buyer, [line(a), line(b)])
    no = r.json()["checkout"]["checkout_no"]
    await _restrict(env, b, ["usdt_trc20"])
    view = (await buyer.get(f"{API}/checkouts/{no}")).json()
    assert set(view["channel_totals"]) == {"usdt_trc20"}
    r = await buyer.post(f"{API}/checkouts/{no}/pay", json={"channel": "zpay_alipay"})
    assert r.status_code == 422 and _code(r) == "channel_not_allowed"
    # the members now share nothing: told to check out separately
    await _restrict(env, a, ["zpay_alipay"])
    r = await buyer.post(f"{API}/checkouts/{no}/pay", json={"channel": "usdt_trc20"})
    assert r.status_code == 422 and _code(r) == "channel_conflict_in_cart"
    await _restrict(env, a, None)
    r = await buyer.post(f"{API}/checkouts/{no}/pay", json={"channel": "usdt_trc20"})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- payment challenge gate
async def test_the_challenge_gate_refuses_before_reserving_the_payment(env, mock):  # noqa: F811
    await enable(env)
    await _shop(env)
    p = await env.product(mode="manual", price=1000, floor=100)
    buyer, _ = await env.login("buyer")
    o = await buy(buyer, p)
    body = await challenge(buyer, o["id"], channel="zpay_alipay")  # allowed when issued
    await _restrict(env, p, ["usdt_trc20"])
    # no challenge is issued for a refused channel
    r = await buyer.post(
        f"{API}/security/challenges",
        json={
            "action": "payment_initiation",
            "target": "order",
            "ref": o["id"],
            "channel": "zpay_alipay",
        },
    )
    assert r.status_code == 422 and _code(r) == "channel_not_allowed"
    # a proof obtained earlier is refused BEFORE the reservation: the payment is not "uncertain"
    r = await buyer.post(f"{API}/orders/{o['id']}/pay", json=body)
    assert r.status_code == 422 and _code(r) == "channel_not_allowed"
    ok = await challenge(buyer, o["id"], channel="usdt_trc20")
    r = await buyer.post(f"{API}/orders/{o['id']}/pay", json=ok)
    assert r.status_code == 200, r.text


async def test_the_allow_list_of_another_tenant_never_leaks(env):
    await _shop(env)
    mine = await env.product(mode="manual", price=1000, floor=100)
    foreign = await env.product(mode="manual", price=1000, floor=100, tenant_id=env.other_tenant_id)
    await _restrict_other(env, foreign, ["usdt_trc20"])
    buyer, _ = await env.login("buyer")
    # a foreign product id in the cart is "not found", never priced with its list
    r = await checkout(buyer, [line(mine), line(foreign)])
    assert r.status_code == 404
    async with env.api_session() as db:
        assert await paychannels.for_products(db, env.tenant_id, [foreign.id, uuid.uuid4()]) is None


async def _restrict_other(env, product, channels):
    async with env.owner_session(env.other_tenant_id) as db:
        await db.execute(
            text("UPDATE products SET pay_channels = :c WHERE id = :p"),
            {"c": channels, "p": str(product.id)},
        )
        await db.commit()
