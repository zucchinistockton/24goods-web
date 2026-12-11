"""Half-price eligibility checks, procurement side (issue #27, review-v12 §20.4).

The API sealed the buyer's account session into ``half_price_checks`` (AAD = tenant + check id) and
asks here to read eligibility. This is the ONLY place the session is opened. It lives in memory for
the one read, the row's ``blob`` is nulled afterwards (also on every error path), and nothing about
the session is logged, stored in ``detail`` or returned.

Methods (owner setting ``half_price_check``, stored on the row at creation):

* ``vendor_preflight``: the chain of ADR-068 (:func:`_via_preflight`) — the supplier's preflight
  (``ZovoCardSupplier.half_price_check``), then zzshu's subscription lookup, then ChatGPT's own
  promotion list, stopping at the first source that settles the question.
* ``chatgpt_direct``: :mod:`app.procurement.chatgpt_check` (plain read of the buyer's own account
  check; rate limited per buyer and globally; ``unavailable`` when ChatGPT refuses).
* ``manual``: never reaches this module (staff decide in the console).

:func:`diagnose` is the staff tool of the same sources (Procurement -> Regions -> Half-price check):
one pasted session, every source asked once, every answer reported, nothing stored.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import undefer

from app.core.db import tenant_session
from app.core.ratelimit import hit
from app.models import HalfPriceCheck, SupplierAccount, SupplierOffer, Tenant
from app.procurement import chatgpt_check, service
from app.procurement.context import ProcurementContext
from app.suppliers.base import HalfCheck, SupplierError
from app.suppliers.direct_credential import CredentialError, validate_credential
from app.suppliers.gpt_session import GptSessionError, jwt_claims
from app.suppliers.registry import SupplierConfigError

log = logging.getLogger("app.procurement.halfcheck")

MAX_AGE = timedelta(minutes=15)  # a sealed session older than this is wiped, never used
PER_BUYER = (3, 600)  # chatgpt_direct reads per buyer per 10 minutes
DEDUP_TTL = timedelta(hours=6)  # the same session token is not re-read from ChatGPT within this
GLOBAL = (60, 3600)  # chatgpt_direct reads per hour PER TENANT (the egress IP is shared)
# ADR-068: ChatGPT reads a buyer may cause per hour as the LAST step of the vendor_preflight chain,
# on top of PER_BUYER / GLOBAL. ``app_procurement`` cannot read ``users`` (no grant), so the API's
# 24 h account-age gate cannot be mirrored here: this budget is the bound on the escalation.
ESCALATE = (2, 3600)


@dataclass(frozen=True)
class Outcome:
    status: str  # passed | ineligible | unavailable | session_invalid
    reason: str = ""
    detail: dict[str, Any] | None = None
    account_mask: str | None = None
    account_hmac: str | None = None  # keyed binding of the checked account (never the identity)


def identity_of(product: str, credential: str) -> str | None:
    """The canonical identity of the account a session belongs to, taken ONLY from the claims of
    the session's ``accessToken``: the ChatGPT account id, else the user id, else the lower-cased
    profile e-mail. The sibling JSON fields (``account.id``, ``user.email``) are buyer-editable and
    are ignored: forging a claim breaks the token's signature, so the vendor refuses that token
    before any charge. ``None`` when none can be derived (Claude / Grok sessions, a token that is
    not a JWT): the caller fails closed. Never logged."""
    if product != "gpt":
        return None
    try:
        start = credential.find("{")
        data, _ = json.JSONDecoder().raw_decode(credential[max(start, 0) :])
    except ValueError:
        return None
    token = data.get("accessToken") if isinstance(data, dict) else None
    if not isinstance(token, str):
        return None
    try:
        claims = jwt_claims(token)
    except GptSessionError:
        return None
    auth = claims.get("https://api.openai.com/auth")
    profile = claims.get("https://api.openai.com/profile")
    aid = auth.get("chatgpt_account_id") if isinstance(auth, dict) else None
    if isinstance(aid, str) and aid:
        return f"acct:{aid}"
    uid = auth.get("user_id") if isinstance(auth, dict) else None
    if isinstance(uid, str) and uid:
        return f"user:{uid}"
    email = profile.get("email") if isinstance(profile, dict) else None
    if isinstance(email, str) and "@" in email:
        return f"mail:{email.strip().lower()}"
    return None


def binding_of(
    ctx: ProcurementContext, tenant_id: uuid.UUID, product: str, credential: str
) -> str | None:
    ident = identity_of(product, credential)
    if ident is None or ctx.cred_opener is None:
        return None
    return ctx.cred_opener.account_binding(str(tenant_id), ident)


async def verify_account(
    ctx: ProcurementContext,
    db: Any,
    tenant_id: uuid.UUID,
    order_id: uuid.UUID,
    product: str,
    credential: str,
) -> str | None:
    """Execution-time binding (before any vendor call): ``None`` = go on, else the refusal code.

    The order's session must belong to the account the half-price check was made for. A check made
    with a session (``vendor_preflight`` / ``chatgpt_direct``) carries ``account_hmac``; an order
    without a check is no concern of this function (the engine excludes half-price sources for it).
    A ``manual`` check has no session to bind (staff decide)."""
    row = (
        await db.execute(
            select(HalfPriceCheck.method, HalfPriceCheck.account_hmac).where(
                HalfPriceCheck.tenant_id == tenant_id, HalfPriceCheck.order_id == order_id
            )
        )
    ).first()
    if row is None or row.method == "manual":
        return None
    have = binding_of(ctx, tenant_id, product, credential)
    if have is None or row.account_hmac is None:
        return "half_check_account_mismatch"  # a session-bearing plan without an identity
    if not hmac.compare_digest(have, row.account_hmac):
        return "half_check_account_mismatch"
    return None


async def _finish(
    ctx: ProcurementContext, tenant_id: uuid.UUID, check_id: uuid.UUID, out: Outcome
) -> None:
    """Record the outcome and wipe the sealed session in the same statement."""
    async with tenant_session(ctx.maker, tenant_id) as db:
        values: dict[str, Any] = {
            "status": out.status,
            "reason": out.reason[:48] or None,
            "detail": out.detail,
            "blob": None,
            "decided_at": datetime.now(timezone.utc),
        }
        if out.account_hmac:
            values["account_hmac"] = out.account_hmac
        if out.account_mask:
            # keep the mask derived from the sealed session itself (the API binds the order's
            # session to it); the vendor's own mask only fills a row that has none
            values["email_masked"] = func.coalesce(
                HalfPriceCheck.__table__.c.email_masked, out.account_mask
            )
        await db.execute(
            update(HalfPriceCheck.__table__)
            .where(
                HalfPriceCheck.__table__.c.id == check_id,
                HalfPriceCheck.__table__.c.tenant_id == tenant_id,
            )
            .values(**values)
        )
        await db.commit()


async def _source(
    ctx: ProcurementContext, tenant_id: uuid.UUID, row: Any
) -> tuple[service.SupplierRef, dict[str, Any]] | None:
    """The primary enabled source of the target (same rule as the API's ``requirement``)."""
    async with tenant_session(ctx.maker, tenant_id) as db:
        match = (
            SupplierOffer.variant_id == row.variant_id
            if row.variant_id is not None
            else SupplierOffer.variant_id.is_(None)
        )
        rows = (
            await db.execute(
                select(SupplierOffer.params, SupplierAccount)
                .join(SupplierAccount, SupplierAccount.id == SupplierOffer.supplier_id)
                .where(
                    SupplierOffer.tenant_id == tenant_id,
                    SupplierOffer.product_id == row.product_id,
                    match,
                    SupplierOffer.enabled.is_(True),
                    SupplierOffer.kind.in_(("cdk", "direct")),
                    SupplierAccount.enabled.is_(True),
                    SupplierAccount.adapter == "zovocard",
                )
                .order_by(SupplierOffer.priority, SupplierOffer.created_at)
            )
        ).all()
        # the source must still sell the plan / country the check was made for
        r = next(
            (
                x
                for x in rows
                if (x.params or {}).get("plan") == row.plan
                and (x.params or {}).get("payment_country") == row.country
            ),
            None,
        )
        kind = await db.scalar(select(Tenant.kind).where(Tenant.id == tenant_id))
    if r is None or kind != service.PLATFORM:
        return None
    params, s = r
    ref = service.SupplierRef(s.id, s.tenant_id, s.code, s.adapter, s.env, s.health)
    return ref, dict(params or {})


def _quote_view(quote: tuple[int, str, int] | None) -> dict[str, Any] | None:
    if quote is None:
        return None
    minor, currency, exp = quote
    return {"amount_minor": minor, "currency": currency, "exponent": exp}


async def _via_zovocard(
    ctx: ProcurementContext, tenant_id: uuid.UUID, row: Any, credential: str
) -> Outcome:
    found = await _source(ctx, tenant_id, row)
    if found is None:
        return Outcome("unavailable", "no_source")
    ref, params = found
    try:
        supplier = service.make_supplier(ctx, ref)
    except SupplierConfigError:
        return Outcome("unavailable", "not_configured")
    try:
        fn = getattr(supplier, "half_price_check", None)
        if fn is None:
            return Outcome("unavailable", "not_supported")
        try:
            res = await asyncio.wait_for(
                fn(
                    row.vendor_product,
                    row.plan,
                    params.get("payment_country"),
                    params.get("payment_currency"),
                    credential,
                ),
                ctx.settings.half_check_timeout_s,
            )
        except asyncio.TimeoutError:
            return Outcome("unavailable", "timeout")
        except SupplierError as exc:
            return Outcome("unavailable", exc.reason)
    finally:
        await supplier.aclose()
    return _outcome_of(res)


# A "no" that ONE source cannot settle (ADR-068, owner 2026-12-11): ZovoCard did not PRICE the
# half-price plan (``plan_not_quoted`` / ``no_quotes``), or zzshu's lookup says the account has no
# half-price promotion. An account ChatGPT itself lists the 50 % ``plus`` campaign for came back
# like this from both vendors, so such an answer never refuses a buyer on its own: the next source
# is asked, and if none settles it the check is ``unavailable`` (staff see every answer).
SOFT_NO = frozenset({"plan_not_quoted", "no_quotes", "no_half_price_promo"})


def _outcome_of(res: HalfCheck) -> Outcome:
    detail = {
        "quote": _quote_view(res.quote),
        "current_plan": res.current_plan,
        "promotions": list(res.promotions),
    }
    if res.status == "eligible":
        return Outcome("passed", "", detail, res.account_mask)
    if res.status == "ineligible":
        return Outcome("ineligible", res.reason or "not_eligible", detail, res.account_mask)
    if res.status == "unavailable" and res.reason in SOFT_NO:
        # ADR-068: what the vendor DID say (its quote map, the account's plan) is what staff read
        return Outcome(res.status, res.reason, detail, res.account_mask)
    return Outcome(res.status, res.reason, None)


# the primary could not answer for a reason the standby cannot cure either: the plan / region is no
# longer sold there, or the source is not set up (the order would have nowhere to run)
NO_FALLBACK = frozenset({"no_source", "not_configured", "not_supported", "invalid_offer"})


async def _standby(ctx: ProcurementContext, tenant_id: uuid.UUID) -> service.SupplierRef | None:
    """The enabled zzshu supplier of the platform tenant (it needs no offer for the product: the
    lookup reads the account, and the order still runs at the primary)."""
    async with tenant_session(ctx.maker, tenant_id) as db:
        s = (
            await db.execute(
                select(SupplierAccount)
                .where(
                    SupplierAccount.tenant_id == tenant_id,
                    SupplierAccount.adapter == "zzshu",
                    SupplierAccount.enabled.is_(True),
                )
                .order_by(SupplierAccount.priority, SupplierAccount.created_at)
                .limit(1)
            )
        ).scalar_one_or_none()
        kind = await db.scalar(select(Tenant.kind).where(Tenant.id == tenant_id))
    if s is None or kind != service.PLATFORM:
        return None
    return service.SupplierRef(s.id, s.tenant_id, s.code, s.adapter, s.env, s.health)


async def _via_standby(
    ctx: ProcurementContext, tenant_id: uuid.UUID, row: Any, credential: str
) -> Outcome | None:
    """zzshu's subscription lookup; ``None`` = no standby for this check (none configured, or a
    plan the lookup does not know). Every failure is ``unavailable``, never an exception: the
    primary's outcome must survive a broken standby."""
    if row.vendor_product != "gpt" or row.plan != "plus_half":
        return None
    try:
        ref = await _standby(ctx, tenant_id)
    except Exception as exc:
        log.warning("half-check standby lookup failed error=%s", type(exc).__name__)
        return Outcome("unavailable", "standby_failed")
    if ref is None:
        return None
    try:
        supplier = service.make_supplier(ctx, ref)
    except SupplierConfigError:
        return Outcome("unavailable", "standby_not_configured")
    try:
        fn = getattr(supplier, "half_price_check", None)
        if fn is None:
            return None
        res = await asyncio.wait_for(
            fn(row.vendor_product, row.plan, row.country, None, credential),
            ctx.settings.half_check_standby_timeout_s,
        )
    except asyncio.TimeoutError:
        return Outcome("unavailable", "timeout")
    except SupplierError as exc:
        return Outcome("unavailable", exc.reason)
    except Exception as exc:  # the exception text is not logged (it could quote the reply)
        log.warning("half-check standby failed error=%s", type(exc).__name__)
        return Outcome("unavailable", "standby_failed")
    finally:
        await supplier.aclose()
    return _outcome_of(res)


def _decisive(out: Outcome) -> bool:
    """Does this answer settle the question? A pass, a dead session, or a refusal that describes
    the ACCOUNT (an active or recovering subscription, a vendor block) does. A :data:`SOFT_NO`
    does not: it says the source did not price or did not list the offer, which the next source
    may contradict."""
    if out.status in ("passed", "session_invalid"):
        return True
    return out.status == "ineligible" and out.reason not in SOFT_NO


def _settle(asked: list[tuple[str, Outcome]]) -> Outcome:
    """The outcome of the chain: the first source that settled it, else ``unavailable``. Every
    source's answer is kept in ``detail['asked']`` (status and machine reason only) so staff can
    see who said what; the buyer is told the coarse status only."""
    seen = [{"supplier": n, "status": o.status, "reason": o.reason} for n, o in asked]
    mask = next((o.account_mask for _n, o in asked if o.account_mask), None)
    for i, (name, out) in enumerate(asked):
        if not _decisive(out):
            continue
        detail: dict[str, Any] = {**(out.detail or {}), "asked": seen}
        if i:  # not the primary: name the source that settled it and what the primary had said
            detail["via"] = name
            detail["primary"] = asked[0][1].reason
        return replace(out, detail=detail, account_mask=out.account_mask or mask)
    # nobody settled it: "unavailable" with what the FIRST source said, never "not eligible" on a
    # soft no alone (ADR-068); ``asked`` carries what the others said
    first = asked[0][1] if asked else Outcome("unavailable", "no_source")
    return Outcome("unavailable", first.reason, {"asked": seen}, mask)


async def _escalate_chatgpt(
    ctx: ProcurementContext, tenant_id: uuid.UUID, row: Any, credential: str
) -> Outcome | None:
    """ChatGPT's own promotion list, the LAST word of the chain (ADR-068): it is the account's own
    offer, so it settles what the resellers could not. Asked only when no vendor settled the
    question, at most :data:`ESCALATE` times per buyer per hour on top of the method's own per
    buyer / per tenant budgets, and only where the worker configured a client (a deployment or a
    test without one never escalates and never reaches out)."""
    if row.vendor_product != "gpt" or ctx.chatgpt_http is None:
        return None
    ok, _ = await hit(ctx.redis, "proc:halfcheck-esc", f"{tenant_id}:{row.user_id}", *ESCALATE)
    if not ok:
        return Outcome("unavailable", "rate_limited")
    try:
        return await _via_chatgpt(ctx, tenant_id, row, credential)
    except Exception as exc:  # the exception text is not logged (it could quote the answer)
        log.warning("half-check escalation failed error=%s", type(exc).__name__)
        return Outcome("unavailable", "escalation_failed")


async def _via_preflight(
    ctx: ProcurementContext, tenant_id: uuid.UUID, row: Any, credential: str
) -> Outcome:
    """Ask the sources in order and stop at the first one that settles it (ADR-068, owner
    2026-12-11; it replaces the fallback + shadow of ADR-060):

    #. **ZovoCard's preflight** — the order runs there and it enforces the plan once more;
    #. **zzshu's read-only lookup** — when ZovoCard could not answer, or only said it does not
       price the plan (unless the refusal is one no other source can cure, :data:`NO_FALLBACK`);
    #. **ChatGPT's account check** — when neither reseller settled it.

    A vendor block (active / recovering subscription, ``purchase_not_yet``, ``quote_error``) is
    still final at the first source that says it, and zzshu / ChatGPT are not asked."""
    asked: list[tuple[str, Outcome]] = []
    out = await _via_zovocard(ctx, tenant_id, row, credential)
    asked.append(("zovocard", out))
    if not _decisive(out) and out.reason not in NO_FALLBACK:
        alt = await _via_standby(ctx, tenant_id, row, credential)
        if alt is not None:
            asked.append(("zzshu", alt))
        if not any(_decisive(o) for _n, o in asked):
            third = await _escalate_chatgpt(ctx, tenant_id, row, credential)
            if third is not None:
                asked.append(("chatgpt", third))
    settled = _settle(asked)
    log.info(
        "half-check chain [%s] -> %s/%s",
        " ".join(f"{n}:{o.status}:{o.reason or '-'}" for n, o in asked),
        settled.status,
        settled.reason or "-",
    )
    return settled


def _token_hash(ctx: ProcurementContext, tenant_id: uuid.UUID, token: str) -> str:
    """Keyed hash of a session token (never the token). Without an opener (cannot happen: the
    credential was just opened) the process token keys it."""
    if ctx.cred_opener is not None:
        return ctx.cred_opener.account_binding(str(tenant_id), f"token:{token}")[:40]
    return hmac.new(
        (ctx.settings.procurement_token or "x").encode(), token.encode(), "sha256"
    ).hexdigest()[:40]


async def _via_chatgpt(
    ctx: ProcurementContext, tenant_id: uuid.UUID, row: Any, credential: str
) -> Outcome:
    if row.vendor_product != "gpt":
        return Outcome("unavailable", "gpt_only")
    try:
        token, account_id = chatgpt_check.session_fields(credential)
    except ValueError:  # the sealed document was not JSON: cannot happen after validation
        return Outcome("unavailable", "unreadable_session")
    # one token is read from ChatGPT once per DEDUP_TTL: the same session cannot be used to poll an
    # account's state. Only a KEYED hash of the token is a Redis key; the value is the earlier
    # coarse outcome (no token, no account data).
    try:  # the long-lived session cookie mints new access tokens: it is the stable identity
        stable = json.loads(credential).get("sessionToken") or token
    except (ValueError, AttributeError):
        stable = token
    dedup_key = f"rl:proc:halfcheck-tok:{tenant_id}:{_token_hash(ctx, tenant_id, str(stable))}"
    try:
        cached = await ctx.redis.get(dedup_key)
    except Exception:  # Redis down: the per-buyer / per-tenant budgets below still apply
        cached = None
    if cached:
        try:
            earlier = json.loads(cached)
            return Outcome(
                str(earlier["status"]), str(earlier.get("reason") or ""), earlier.get("detail")
            )
        except (ValueError, KeyError, TypeError):
            pass
    ok, _ = await hit(ctx.redis, "proc:halfcheck-user", f"{tenant_id}:{row.user_id}", *PER_BUYER)
    if not ok:
        return Outcome("unavailable", "rate_limited")
    # the per-tenant budget is spent only by a read that really goes to ChatGPT (a session that
    # fails locally costs nothing), and one tenant cannot exhaust another's
    ok, _ = await hit(ctx.redis, "proc:halfcheck-global", str(tenant_id), *GLOBAL)
    if not ok:
        await _signal_limit(ctx, tenant_id)
        return Outcome("unavailable", "rate_limited")
    try:
        parsed = await chatgpt_check.read_eligibility(ctx.chatgpt_http, token, account_id)
    except chatgpt_check.CheckUnavailable as exc:
        if exc.reason == "session_expired":
            return Outcome("session_invalid", "session_expired")
        return Outcome("unavailable", exc.reason)
    eligible, why = chatgpt_check.half_eligible(parsed)
    detail = {
        "plan_type": parsed["plan_type"],
        "campaigns": [c["key"] for c in parsed["campaigns"]],
    }
    out = Outcome("passed" if eligible else "ineligible", why, detail)
    try:
        await ctx.redis.set(
            dedup_key,
            json.dumps({"status": out.status, "reason": out.reason, "detail": detail}),
            ex=int(DEDUP_TTL.total_seconds()),
        )
    except Exception as exc:  # nothing depends on the cache being written
        log.info("half-check dedup cache not written error=%s", type(exc).__name__)
    return out


async def _signal_limit(ctx: ProcurementContext, tenant_id: uuid.UUID) -> None:
    """Staff signal (at most one per hour): the ChatGPT read budget is spent, so buyers are being
    refused; switch the check method to ``manual`` / ``vendor_preflight`` in Regions."""
    first, _ = await hit(ctx.redis, "proc:halfcheck-signal", str(tenant_id), 1, 3600)
    if not first:
        return
    from app.core.audit import audit

    async with tenant_session(ctx.maker, tenant_id) as db:
        await audit(
            db,
            tenant_id=tenant_id,
            action="half_check.limit_hit",
            target="tenant:procurement_options",
            detail={"method": "chatgpt_direct", "per_hour": GLOBAL[0], "hint": "switch_to_manual"},
            severity="warning",
        )
        await db.commit()


async def run_check(ctx: ProcurementContext, tenant_id: uuid.UUID, check_id: uuid.UUID) -> Outcome:
    """Read the check, open the session, evaluate, record, wipe. Never raises for a vendor or
    network failure (it becomes ``unavailable``)."""
    async with tenant_session(ctx.maker, tenant_id) as db:
        row = (
            await db.execute(
                select(HalfPriceCheck)
                .options(undefer(HalfPriceCheck.blob))
                .where(HalfPriceCheck.id == check_id, HalfPriceCheck.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise LookupError("check")
        blob = None
        if row.status == "pending" and row.blob is not None:
            blob = bytes(row.blob)
        method = row.method
        age = datetime.now(timezone.utc) - row.created_at
        db.expunge(row)
    if blob is None or method == "manual":
        return Outcome(row.status, row.reason or "")
    out = Outcome("unavailable", "check_failed")
    credential: str | None = None
    try:
        if age > MAX_AGE:
            out = Outcome("unavailable", "check_expired")
        elif ctx.cred_opener is None:
            out = Outcome("unavailable", "not_configured")
        else:
            try:
                credential = ctx.cred_opener.open(
                    blob, tenant_id=str(tenant_id), order_id=str(check_id)
                )
                validate_credential(row.vendor_product, credential)
            except CredentialError:
                out = Outcome("session_invalid", "session_rejected")
            except Exception:  # an unreadable blob (wrong key / tampered): never echo detail
                out = Outcome("unavailable", "unreadable_session")
            else:
                if method == "chatgpt_direct":
                    out = await _via_chatgpt(ctx, tenant_id, row, credential)
                else:
                    out = await _via_preflight(ctx, tenant_id, row, credential)
                bound = binding_of(ctx, tenant_id, row.vendor_product, credential)
                if out.status == "passed" and bound is None:
                    # no identity to bind the order to: a check that could not be bound is no pass
                    out = Outcome("unavailable", "half_check_unsupported")
                else:
                    out = replace(out, account_hmac=bound)
    except Exception as exc:  # any failure is "unavailable"; the exception text is not logged
        log.warning("half-check check=%s failed error=%s", check_id, type(exc).__name__)
        out = Outcome("unavailable", "check_failed")
    finally:
        credential = None
        blob = None
        await _finish(ctx, tenant_id, check_id, out)
    log.info(
        "half-check check=%s method=%s outcome=%s reason=%s",
        check_id,
        method,
        out.status,
        out.reason,
    )
    return out


AAD_DIAG = "halfdiag:"  # namespace of a staff diagnostic seal (no check row, no order)


@dataclass(frozen=True)
class DiagTarget:
    """What a diagnostic is run for: the fields the sources read off a check row."""

    user_id: uuid.UUID  # the admin (their own per-buyer ChatGPT budget is spent)
    product_id: uuid.UUID
    variant_id: uuid.UUID | None
    vendor_product: str
    plan: str
    country: str | None


def _provider_view(name: str, out: Outcome) -> dict[str, Any]:
    d = out.detail or {}
    return {
        "supplier": name,
        "status": out.status,
        "reason": out.reason,
        "quote": d.get("quote"),
        "current_plan": d.get("current_plan"),
        "promotions": list(d.get("promotions") or []),
        "plan_type": d.get("plan_type"),
        "campaigns": list(d.get("campaigns") or []),
    }


async def diagnose(
    ctx: ProcurementContext, tenant_id: uuid.UUID, target: DiagTarget, nonce: uuid.UUID, blob: bytes
) -> dict[str, Any]:
    """Staff diagnostic (ADR-068, owner 2026-12-11): ask EVERY source about one pasted session and
    report all of their answers plus the verdict the buyer's check would reach now.

    Opens the session in memory for this one call (AAD ``halfdiag:<nonce>``), stores nothing, keeps
    nothing: only each source's status / machine reason, the quote, the account's plan and the
    masked account come back. The ChatGPT read is budgeted and de-duplicated exactly like a
    buyer's (one session is read from ChatGPT once per 6 h), so a diagnostic cannot be used to poll
    an account."""
    if ctx.cred_opener is None:
        return {"error": "not_configured", "providers": [], "verdict": None}
    credential = ctx.cred_opener.open(blob, tenant_id=str(tenant_id), order_id=f"{AAD_DIAG}{nonce}")
    asked: list[tuple[str, Outcome]] = []
    try:
        try:
            validate_credential(target.vendor_product, credential)
        except CredentialError as exc:
            return {"error": f"session_{exc.code}", "providers": [], "verdict": None}
        asked.append(("zovocard", await _via_zovocard(ctx, tenant_id, target, credential)))
        alt = await _via_standby(ctx, tenant_id, target, credential)
        asked.append(("zzshu", alt if alt is not None else Outcome("unavailable", "no_standby")))
        if ctx.chatgpt_http is None:
            asked.append(("chatgpt", Outcome("unavailable", "not_configured")))
        else:
            asked.append(("chatgpt", await _via_chatgpt(ctx, tenant_id, target, credential)))
    finally:
        credential = ""
    settled = _settle(asked)
    log.info(
        "half-check diagnose [%s] -> %s/%s",
        " ".join(f"{n}:{o.status}:{o.reason or '-'}" for n, o in asked),
        settled.status,
        settled.reason or "-",
    )
    return {
        "plan": target.plan,
        "country": target.country,
        "account": settled.account_mask,
        "verdict": {"status": settled.status, "reason": settled.reason},
        "providers": [_provider_view(n, o) for n, o in asked],
    }


async def wipe_stale(ctx: ProcurementContext) -> int:
    """Sweeper: null every sealed check session older than the age bound (procurement died between
    the API's insert and the read) and drop unused checks older than two days."""
    n = 0
    async with tenant_session(ctx.maker, None) as db:
        res = await db.execute(
            text(
                "UPDATE half_price_checks SET blob = NULL, "
                "status = CASE WHEN status = 'pending' THEN 'unavailable' ELSE status END, "
                "reason = CASE WHEN status = 'pending' THEN 'check_expired' ELSE reason END "
                "WHERE blob IS NOT NULL AND created_at < now() - make_interval(secs => :age)"
            ),
            {"age": MAX_AGE.total_seconds()},
        )
        n += int(res.rowcount or 0)  # type: ignore[attr-defined]
        res = await db.execute(
            text(
                "DELETE FROM half_price_checks WHERE order_id IS NULL "
                "AND created_at < now() - interval '2 days'"
            )
        )
        n += int(res.rowcount or 0)  # type: ignore[attr-defined]
        await db.commit()
    return n
