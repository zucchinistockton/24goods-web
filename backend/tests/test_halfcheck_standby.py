"""ADR-068 (owner 2026-12-11; it replaces the fallback + shadow of ADR-060): the half-price check
asks its sources IN ORDER and stops at the first one that SETTLES the question - ZovoCard's
preflight, then zzshu's read-only lookup, then ChatGPT's own promotion list.

* a vendor answer about the ACCOUNT (an active / recovering subscription, a blocking reason, a
  rejected session) is final at once and the next source is not asked;
* "I did not price that plan" / "my list shows no promotion" is NOT: the next source is asked;
* nothing settled it -> ``unavailable`` (never "not eligible" on a soft no alone), with every
  source's answer in ``detail['asked']`` for staff.

Real ZovoCard and zzshu adapters against their mocks, a stub ChatGPT transport, the real check."""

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
from tests.test_half_price import API, _acct, _chatgpt, _check, _order, _setup, _status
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


async def _asked(env, check_id: str) -> list[tuple[str, str, str]]:
    """``detail['asked']`` as ``(supplier, status, reason)`` triples, in the order asked."""
    d = await _detail(env, check_id)
    return [(a["supplier"], a["status"], a["reason"]) for a in d.get("asked", [])]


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
    primary = "timeout" if how == "timeout" else "timeout_after_send"
    assert d["via"] == "zzshu" and d["primary"] == primary
    assert await _asked(env, chk["id"]) == [
        ("zovocard", "unavailable", primary),
        ("zzshu", "passed", ""),
    ]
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


async def test_a_zzshu_account_refusal_in_fallback_refuses_with_a_coarse_reason(env, hp):
    """A live subscription is a fact about the account: it settles the question for good."""
    await _setup(env, hp)
    await _standby(env, hp, MockZzshu(lookup="active"))
    await _zovo_down(env, hp)
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert chk["status"] == "ineligible" and chk["reason"] == "not_eligible"
    assert chk["account"] is None and chk["quote"] is None and chk["usable"] is False
    assert (await _status(env, chk["id"]))[:2] == ("ineligible", "subscription_active")
    assert await _asked(env, chk["id"]) == [
        ("zovocard", "unavailable", "timeout"),
        ("zzshu", "ineligible", "subscription_active"),
    ]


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
    assert await _asked(env, chk["id"]) == [
        ("zovocard", "unavailable", "timeout"),
        ("zzshu", "unavailable", {"down": "zz_50210", "garbled": "lookup_unreadable",
                                  "slow": "timeout"}[lookup]),
    ]  # fmt: skip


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


# ------------------------------------------------------- a plan the vendor did not price (ADR-068)
async def test_a_plan_the_vendor_does_not_price_is_settled_by_zzshu(env, hp, caplog):
    """The heart of ADR-068: ZovoCard quoting no ``plus_half`` is not a verdict on the account (it
    refused an account ChatGPT lists the 50 % campaign for), so zzshu is asked and decides."""
    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False  # ZovoCard does not quote plus_half
    zz = MockZzshu()  # zzshu says eligible
    await _standby(env, hp, zz)
    buyer, _ = await env.login("buyer")
    session = gpt_session(new_marker())
    with caplog.at_level(logging.DEBUG):
        chk = (await _check(buyer, hp, session)).json()
    assert chk["status"] == "passed" and chk["usable"] is True
    assert (await _status(env, chk["id"]))[:2] == ("passed", None)
    d = await _detail(env, chk["id"])
    assert d["via"] == "zzshu" and d["primary"] == "plan_not_quoted"
    assert await _asked(env, chk["id"]) == [
        ("zovocard", "unavailable", "plan_not_quoted"),
        ("zzshu", "passed", ""),
    ]
    assert zz.lookups == 1
    # the buyer can order, and the order is SENT to ZovoCard: ADR-068 also stops the execution
    # gate from refusing a plan the preflight did not price, so the vendor itself decides there
    r = await _order(buyer, hp, session, chk["id"])
    assert r.status_code == 200, r.text
    order = r.json()
    await pay_order(env, buyer, order)
    await env.drain()
    await hp.run()
    assert (await _job(hp, order)).state in ("accepted_pending", "fulfilled")
    assert vendor.direct_executions == 1
    # nothing of the lookup reply but the verdict is kept or logged
    dump = json.dumps(d) + caplog.text
    assert zz.lookup_email not in dump and "sub_mock_1" not in dump
    assert "accessToken" not in caplog.text


async def test_an_empty_quote_map_is_no_quotes_and_is_not_a_refusal(env, hp):
    """The vendor quoting NOTHING at all reads as ``no_quotes``, the same soft answer."""
    vendor = await _setup(env, hp)
    vendor.direct_quotes_null = True  # the vendor prices nothing at all for this account
    await _standby(env, hp, MockZzshu())
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert chk["status"] == "passed"
    assert (await _asked(env, chk["id"]))[0] == ("zovocard", "unavailable", "no_quotes")


# --------------------------------------------------------------- escalation to ChatGPT (ADR-068)
async def test_chatgpt_settles_what_neither_vendor_would(env, hp):
    """Both resellers only say "no promotion in my list"; ChatGPT lists the 50 % ``plus`` campaign
    for the very account, and its own list is the last word."""
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=_acct("free", {"plus": {"id": "c1", "metadata": {}}}))

    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False
    zz = MockZzshu(lookup="ineligible")
    await _standby(env, hp, zz)
    hp.ctx.chatgpt_http = _chatgpt(handler)
    buyer, _ = await env.login("buyer")
    session = gpt_session(new_marker())
    chk = (await _check(buyer, hp, session)).json()
    assert chk["status"] == "passed" and chk["usable"] is True
    d = await _detail(env, chk["id"])
    assert d["via"] == "chatgpt" and d["primary"] == "plan_not_quoted"
    assert await _asked(env, chk["id"]) == [
        ("zovocard", "unavailable", "plan_not_quoted"),
        ("zzshu", "ineligible", "no_half_price_promo"),
        ("chatgpt", "passed", ""),
    ]
    assert len(seen) == 1 and zz.lookups == 1
    assert (await _order(buyer, hp, session, chk["id"])).status_code == 200


async def test_chatgpt_refusing_the_account_is_final(env, hp):
    """ChatGPT lists no campaign for a free account: that IS the account's own offer list."""
    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False
    await _standby(env, hp, MockZzshu(lookup="ineligible"))
    hp.ctx.chatgpt_http = _chatgpt(lambda _r: httpx.Response(200, json=_acct("free")))
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert chk["status"] == "ineligible" and chk["reason"] == "not_eligible"
    assert (await _status(env, chk["id"]))[:2] == ("ineligible", "no_promotion")
    assert (await _asked(env, chk["id"]))[2] == ("chatgpt", "ineligible", "no_promotion")


async def test_without_a_chatgpt_client_a_soft_no_is_unavailable_never_ineligible(env, hp):
    """No ChatGPT client configured (a deployment or a test): nothing reaches out, and a soft no
    from both vendors leaves the check ``unavailable`` - the buyer is never told "not eligible"."""
    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False
    await _standby(env, hp, MockZzshu(lookup="ineligible"))
    assert hp.ctx.chatgpt_http is None
    buyer, _ = await env.login("buyer")
    chk = (await _check(buyer, hp, gpt_session(new_marker()))).json()
    assert chk["status"] == "unavailable" and chk["reason"] == "check_unavailable"
    assert (await _status(env, chk["id"]))[:2] == ("unavailable", "plan_not_quoted")
    assert [a[0] for a in await _asked(env, chk["id"])] == ["zovocard", "zzshu"]


async def test_the_escalation_budget_bounds_the_chatgpt_reads_per_buyer(env, hp):
    """ADR-068: the escalation is the last step of a chain, so it gets a budget of its own
    (``app_procurement`` cannot read ``users``, so the API's account-age gate cannot be mirrored
    here). The third check of the hour does not reach ChatGPT."""
    calls: list[int] = []

    def handler(_req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=_acct("free", {"plus": {"id": "c", "metadata": {}}}))

    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False
    await _standby(env, hp, MockZzshu(lookup="ineligible"))
    hp.ctx.chatgpt_http = _chatgpt(handler)
    buyer, _ = await env.login("buyer")
    out: list[str] = []
    for _ in range(3):
        out.append((await _check(buyer, hp, gpt_session(new_marker()))).json()["status"])
    assert out == ["passed", "passed", "unavailable"]  # ESCALATE = 2 per buyer per hour
    assert len(calls) == 2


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
    # ADR-068: the flag is matched INSIDE the vendor's wording, and neither word contains the other
    worded = f" {HALF_ELIGIBLE}\uff085\u6298\uff09"  # "eligible (50% off)", as the vendor words it
    v = lookup_verdict({**base, "plus_half": worded, "plus_half_id": ""})
    assert v.status == "eligible" and v.promotions == ()
    v = lookup_verdict({**base, "plus_half": f"{HALF_INELIGIBLE}\uff08\u672c\u6708\uff09"})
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


# --------------------------------------------------------- the staff diagnostic (ADR-068)
DIAG = f"{API}/admin/procurement/half-checks/diagnose"


async def test_the_diagnostic_asks_every_source_and_keeps_nothing(env, hp):
    """Procurement -> Regions -> Half-price check: one session, every source's own answer, the
    verdict a buyer would get now, and no row / no session kept."""
    vendor = await _setup(env, hp)
    vendor.direct_half_eligible = False  # the disagreement the owner reported
    zz = MockZzshu(lookup="ineligible")
    await _standby(env, hp, zz)
    hp.ctx.chatgpt_http = _chatgpt(
        lambda _r: httpx.Response(200, json=_acct("free", {"plus": {"id": "c1", "metadata": {}}}))
    )
    admin, _ = await env.login("admin")
    session = gpt_session(new_marker())
    r = await admin.post(DIAG, json={"session": session})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["plan"] == "plus_half" and out["country"] is None  # the offer sets no country
    assert out["session"]["account"] == "r***@example.com" and out["session"]["expired"] is False
    assert out["verdict"] == {"status": "passed", "reason": ""}
    assert [(p["supplier"], p["status"], p["reason"]) for p in out["providers"]] == [
        ("zovocard", "unavailable", "plan_not_quoted"),
        ("zzshu", "ineligible", "no_half_price_promo"),
        ("chatgpt", "passed", ""),
    ]
    assert out["providers"][2]["campaigns"] == ["plus"] and out["providers"][2]["plan_type"] == (
        "free"
    )
    # no check row, no session anywhere; the audit keeps the masked account and the verdicts only
    assert await env.scalar("SELECT count(*) FROM half_price_checks") == 0
    detail = await env.scalar(
        "SELECT detail FROM audit_log WHERE action = 'half_check.diagnosed' "
        "ORDER BY id DESC LIMIT 1"
    )
    detail = detail if isinstance(detail, dict) else json.loads(detail or "{}")
    assert detail["verdict"]["status"] == "passed" and detail["account"] == "r***@example.com"
    assert [s["supplier"] for s in detail["sources"]] == ["zovocard", "zzshu", "chatgpt"]
    assert session[:24] not in json.dumps(detail)


async def test_the_diagnostic_is_platform_staff_only_and_checks_the_session(env, hp):
    await _setup(env, hp)
    buyer, _ = await env.login("buyer")
    assert (await buyer.post(DIAG, json={"session": gpt_session(new_marker())})).status_code == 403
    admin, _ = await env.login("admin")
    r = await admin.post(DIAG, json={"session": "not a session"})
    assert r.status_code == 422 and r.json()["error"]["code"].startswith("session_")
