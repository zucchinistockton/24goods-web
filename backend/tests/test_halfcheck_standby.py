"""ADR-060 (issue #131 §2): the zzshu subscription lookup as FALLBACK and SHADOW of the ZovoCard
half-price preflight (owner decision 2026-12-10).

* fallback: zzshu decides only when ZovoCard could not answer (timeout / vendor error);
* shadow: on ZovoCard's ``plan_not_quoted`` zzshu's verdict is recorded and the refusal stands;
* every other ZovoCard answer is final and zzshu is never asked.

Real ZovoCard and zzshu adapters against their mocks, the real procurement check."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import replace

import httpx
import pytest
from sqlalchemy import text

from app.devtools.mock_zzshu import OK_KEY, MockZzshu, create_mock_zzshu
from app.suppliers.base import HalfCheck, Outcome, SupplierError
from app.suppliers.zzshu import ZzshuClient, ZzshuConfig, ZzshuSupplier
from app.suppliers.zzshu.supplier import HALF_ELIGIBLE, HALF_INELIGIBLE, lookup_verdict
from tests.helpers import pay_order
from tests.test_half_price import _check, _order, _setup, _status
from tests.test_procurement_direct import DUp, _job, gpt_session, new_marker


@pytest.fixture
async def hp(env):
    u = DUp(env)
    await u.start()
    yield u
    await u.close()


async def _zovo_id(env) -> uuid.UUID:
    return await env.scalar("SELECT id FROM suppliers WHERE adapter = 'zovocard'")


async def _standby(env, hp, zz: MockZzshu, *, tenant_id=None) -> uuid.UUID:
    """A zzshu supplier with NO enabled offer for the product: the lookup needs none."""
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_mock_zzshu(zz)))
    client = ZzshuClient(
        ZzshuConfig(base_url="http://mockzz/api/v1/third-party", api_key=OK_KEY, env="sandbox"),
        http=http,
    )
    sup = ZzshuSupplier("zzshu", client, hp.mocks[await _zovo_id(env)])
    hp.zz_http = http
    if tenant_id is not None:  # another tenant's zzshu: a bare supplier row of that tenant
        sid = uuid.uuid4()
        async with env.owner_session(tenant_id) as db:
            await db.execute(
                text(
                    "INSERT INTO suppliers (id, tenant_id, code, adapter, label, env, enabled, "
                    "priority, settings, health) VALUES (:i, :t, 'zzshu', 'zzshu', 'zzshu', "
                    "'sandbox', true, 20, '{}'::jsonb, 'ok')"
                ),
                {"i": sid, "t": tenant_id},
            )
            await db.commit()
        hp.mocks[sid] = sup
        return sid
    sid, _oid = await hp.supplier(
        sup,
        code="zzshu",
        adapter="zzshu",
        params={"product": "gpt", "plan": "plus", "payment_country": "PH"},
        priority=20,
    )
    async with env.owner_session() as db:
        await db.execute(
            text("UPDATE supplier_offers SET enabled = false WHERE supplier_id = :s"), {"s": sid}
        )
        await db.commit()
    return sid


async def _zovo_down(env, hp, how: str = "timeout") -> None:
    """ZovoCard's half-price read does not answer: a hang past the timeout, or a vendor error."""
    zovo = hp.mocks[await _zovo_id(env)]

    async def hang(*_a, **_k):
        await asyncio.sleep(5)

    async def error(*_a, **_k):
        raise SupplierError(
            "supplier error", outcome=Outcome.RETRYABLE, error_code="timeout_after_send"
        )

    zovo.half_price_check = hang if how == "timeout" else error
    hp.ctx.settings = replace(hp.ctx.settings, half_check_timeout_s=0.2)


async def _detail(env, check_id: str) -> dict:
    raw = await env.scalar(
        "SELECT detail FROM half_price_checks WHERE id = :i", i=uuid.UUID(check_id)
    )
    return raw if isinstance(raw, dict) else json.loads(raw or "{}")


# --------------------------------------------------------------------------- fallback
@pytest.mark.parametrize("how", ["timeout", "error"])
async def test_zovocard_unavailable_falls_back_to_zzshu_and_the_order_runs_at_zovocard(
    env, hp, how
):
    await _setup(env, hp)
    zz = MockZzshu()
    await _standby(env, hp, zz)
    await _zovo_down(env, hp, how)
    buyer, _ = await env.login("buyer")
    session = gpt_session(new_marker())
    r = await _check(buyer, hp, session)
    assert r.status_code == 200, r.text
    chk = r.json()
    assert chk["status"] == "passed" and chk["usable"] is True and chk["quote"] is None
    assert zz.lookups == 1
    d = await _detail(env, chk["id"])
    assert d["via"] == "zzshu" and d["primary"] == (
        "timeout" if how == "timeout" else "timeout_after_send"
    )
    assert await _status(env, chk["id"]) == ("passed", None, False)  # blob wiped
    # the order is still bound to the checked account and runs at ZovoCard (which enforces the
    # plan once more at execution): zzshu sells nothing here
    r = await _order(buyer, hp, session, chk["id"])
    assert r.status_code == 200, r.text
    order = r.json()
    await pay_order(env, buyer, order)
    await env.drain()
    await hp.run()
    assert (await _job(hp, order)).state in ("accepted_pending", "fulfilled")
    assert zz.creates == 0


@pytest.mark.parametrize(
    ("lookup", "status", "reason"),
    [
        ("ineligible", "ineligible", "no_half_price_promo"),
        ("active", "ineligible", "subscription_active"),
    ],
)
async def test_a_zzshu_refusal_in_fallback_refuses_with_a_coarse_reason(
    env, hp, lookup, status, reason
):
    await _setup(env, hp)
    await _standby(env, hp, MockZzshu(lookup=lookup))
    await _zovo_down(env, hp)
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert chk["status"] == status and chk["reason"] == "not_eligible"
    assert chk["account"] is None and chk["quote"] is None and chk["usable"] is False
    assert (await _status(env, chk["id"]))[:2] == (status, reason)


@pytest.mark.parametrize("lookup", ["down", "garbled", "slow"])
async def test_both_unavailable_stays_unavailable_with_the_primary_reason(env, hp, lookup):
    await _setup(env, hp)
    zz = MockZzshu(lookup="eligible" if lookup == "slow" else lookup)
    if lookup == "slow":
        zz.lookup_delay_s = 5
        hp.ctx.settings = replace(hp.ctx.settings, half_check_standby_timeout_s=0.2)
    await _standby(env, hp, zz)
    await _zovo_down(env, hp)
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert chk["status"] == "unavailable" and chk["reason"] == "check_unavailable"
    assert (await _status(env, chk["id"]))[:2] == ("unavailable", "timeout")
    standby = (await _detail(env, chk["id"]))["standby"]
    assert standby["status"] == "unavailable"
    assert (
        standby["reason"]
        == {"down": "zz_50210", "garbled": "lookup_unreadable", "slow": "timeout"}[lookup]
    )


async def test_no_standby_keeps_the_primary_outcome(env, hp):
    await _setup(env, hp)
    await _zovo_down(env, hp)
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert (await _status(env, chk["id"]))[:2] == ("unavailable", "timeout")


async def test_another_tenants_zzshu_is_never_used(env, hp):
    """Cross-tenant: the standby is looked up inside the check's own (platform) tenant only."""
    await _setup(env, hp)
    zz = MockZzshu()
    await _standby(env, hp, zz, tenant_id=env.other_tenant_id)
    await _zovo_down(env, hp)
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert (await _status(env, chk["id"]))[:2] == ("unavailable", "timeout")
    assert zz.lookups == 0


@pytest.mark.parametrize("reason", ["no_source", "not_configured", "not_supported"])
async def test_no_fallback_when_the_order_could_not_run_at_the_primary(
    env, hp, monkeypatch, reason
):
    """The plan / region is no longer sold at ZovoCard, or the source is not set up: the order
    would have nowhere to run, so zzshu is not asked."""
    from app.procurement import halfcheck as ph

    await _setup(env, hp)
    zz = MockZzshu()
    await _standby(env, hp, zz)

    async def primary(*_a, **_k):
        return ph.Outcome("unavailable", reason)

    monkeypatch.setattr(ph, "_via_zovocard", primary)
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert (await _status(env, chk["id"]))[:2] == ("unavailable", reason)
    assert zz.lookups == 0


# --------------------------------------------------------------------------- shadow
async def test_plan_not_quoted_stands_and_zzshu_is_recorded_beside_it(env, hp, caplog):
    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False  # ZovoCard does not quote plus_half
    zz = MockZzshu()  # zzshu says eligible
    await _standby(env, hp, zz)
    buyer, _ = await env.login("buyer")
    session = gpt_session(new_marker())
    with caplog.at_level(logging.DEBUG):
        chk = (await _check(buyer, hp, session)).json()
    assert chk["status"] == "ineligible" and chk["reason"] == "not_eligible"
    assert chk["usable"] is False
    assert (await _status(env, chk["id"]))[:2] == ("ineligible", "plan_not_quoted")
    d = await _detail(env, chk["id"])
    assert d["shadow"] == {"supplier": "zzshu", "status": "passed", "reason": ""}
    assert zz.lookups == 1
    r = await _order(buyer, hp, session, chk["id"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "half_check_invalid"
    # nothing of the lookup reply but the verdict is kept or logged
    dump = json.dumps(d) + caplog.text
    assert zz.lookup_email not in dump and "sub_mock_1" not in dump
    assert "accessToken" not in caplog.text


async def test_other_zovocard_answers_never_ask_zzshu(env, hp):
    vendor = await _setup(env, hp)
    zz = MockZzshu()
    await _standby(env, hp, zz)
    buyer, _ = await env.login("buyer")
    assert (await _check(buyer, hp, gpt_session(new_marker()))).json()["status"] == "passed"
    vendor.preflight_over = {"subscription_has_active": True}
    c = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert (await _status(env, c["id"]))[:2] == ("ineligible", "subscription_active")
    vendor.preflight_over = {}
    c = (await _check(buyer, hp, gpt_session("INVALIDX"))).json()  # ZovoCard rejects the session
    assert c["status"] == "session_invalid"
    assert zz.lookups == 0


# --------------------------------------------------------------------------- adapter
def test_lookup_verdict_reads_only_the_verdict_fields():
    base = {"ok": True, "email": "x@example.com", "accounts": [{"active": False}]}
    assert lookup_verdict({**base, "plus_half": HALF_ELIGIBLE}).status == "eligible"
    v = lookup_verdict({**base, "plus_half": "", "plus_half_id": "plus-3-months-50-pct-off"})
    assert v.status == "eligible" and v.promotions == ("plus-3-months-50-pct-off",)
    v = lookup_verdict(
        {**base, "plus_half": HALF_ELIGIBLE, "accounts": [{"active": True}], "session_plan": "plus"}
    )
    assert (v.status, v.reason, v.current_plan) == ("ineligible", "subscription_active", "plus")
    v = lookup_verdict({**base, "plus_half": HALF_INELIGIBLE})
    assert (v.status, v.reason) == ("ineligible", "no_half_price_promo")
    for bad in (None, [], {"ok": False, "plus_half": HALF_ELIGIBLE}, {**base, "plus_half": "?"}):
        assert lookup_verdict(bad) == HalfCheck("unavailable", "lookup_unreadable")
    # a promotion id or plan label that is not a short plain token is dropped, not echoed
    v = lookup_verdict(
        {**base, "plus_half": HALF_ELIGIBLE, "plus_half_id": "<b>x</b>", "session_plan": "a" * 99}
    )
    assert v.status == "eligible" and v.promotions == () and v.current_plan is None
    assert v.account_mask is None  # the e-mail is never read


async def test_the_adapter_judges_plus_half_only_and_maps_a_bad_session():
    zz = MockZzshu()
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_mock_zzshu(zz)))
    client = ZzshuClient(
        ZzshuConfig(base_url="http://mockzz/api/v1/third-party", api_key=OK_KEY, env="sandbox"),
        http=http,
    )
    sup = ZzshuSupplier("zzshu", client, None)  # type: ignore[arg-type]
    try:
        s = gpt_session(new_marker())
        assert (await sup.half_price_check("gpt", "plus", None, None, s)).reason == "not_supported"
        assert (await sup.half_price_check("grok", "plus_half", None, None, s)).status == (
            "unavailable"
        )
        assert (await sup.half_price_check("gpt", "plus_half", None, None, "not json")).status == (
            "session_invalid"
        )
        no_id = json.loads(s)
        no_id["account"] = {}
        out = await sup.half_price_check("gpt", "plus_half", None, None, json.dumps(no_id))
        assert (out.status, out.reason) == ("session_invalid", "session_rejected")
        assert zz.lookups == 0  # refused by the vendor before any read
        out = await sup.half_price_check("gpt", "plus_half", "PH", "PHP", s)
        assert out.status == "eligible" and zz.lookups == 1
        assert zz.creates == 0 and zz.orders == {}  # a read: nothing is ordered
    finally:
        await http.aclose()
