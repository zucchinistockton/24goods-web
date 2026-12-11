"""Procurement (review-v12 §4, migration 0023_procurement). All tables tenant-scoped, FORCE RLS.

Supplier secrets are never stored here: they live in the procurement env file, keyed by
``code`` and ``env``. Amounts are ``numeric`` (Decimal) next to a currency, never float.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, Numeric, String, false
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, created_at, updated_at, uuid_pk

AMOUNT = Numeric(20, 6)


class SupplierAccount(Base):
    """One configured supplier (table ``suppliers``)."""

    __tablename__ = "suppliers"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    code: Mapped[str] = mapped_column(String(32))
    adapter: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(80))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    env: Mapped[str] = mapped_column(String(16), default="sandbox")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    min_spendable: Mapped[Decimal] = mapped_column(AMOUNT, default=Decimal(0))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    health: Mapped[str] = mapped_column(String(16), default="unknown")
    health_detail: Mapped[str | None] = mapped_column(String(64))
    last_probe_at: Mapped[datetime | None]
    last_balance: Mapped[Decimal | None] = mapped_column(AMOUNT)
    last_balance_at: Mapped[datetime | None]
    breaker_open: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    breaker_reason: Mapped[str | None] = mapped_column(String(64))
    breaker_at: Mapped[datetime | None]
    breaker_kind: Mapped[str | None] = mapped_column(String(8))  # hard | balance
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class SupplierOffer(Base):
    __tablename__ = "supplier_offers"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    variant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("product_variants.id"))
    kind: Mapped[str] = mapped_column(String(16))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    cost_estimate: Mapped[Decimal | None] = mapped_column(AMOUNT)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    last_check_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_check_at: Mapped[datetime | None]
    # 0027: the supplier named a redemption cost for this offer (the breaker may reserve it)
    cost_known: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ProcurementJob(Base):
    __tablename__ = "procurement_jobs"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    unit_no: Mapped[int] = mapped_column(Integer)
    offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("supplier_offers.id"))
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("suppliers.id"))
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="queued")
    step: Mapped[str] = mapped_column(String(16), default="submit")
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    client_request_id: Mapped[str | None] = mapped_column(String(80))
    request_hash: Mapped[str | None] = mapped_column(String(64))
    upstream_ref: Mapped[str | None] = mapped_column(String(128))
    error_code: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_poll_at: Mapped[datetime | None]
    preflight_expires_at: Mapped[datetime | None]
    cost: Mapped[Decimal | None] = mapped_column(AMOUNT)
    currency: Mapped[str | None] = mapped_column(String(3))
    card_stock_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    manual_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    tried_offer_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), default=list
    )
    upstream_status: Mapped[str | None] = mapped_column(String(32))
    alerted_at: Mapped[datetime | None]
    # 0027: send tracking (see the migration docstring)
    maybe_sent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    recover: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    lease_until: Mapped[datetime | None]
    first_sent_at: Mapped[datetime | None]
    # 0028: masked card number of a purchased card (never the full number)
    card_mask: Mapped[str | None] = mapped_column(String(24))
    # 0029: masked account e-mail of an upstream_direct job (never the session)
    account_mask: Mapped[str | None] = mapped_column(String(64))
    # 0033 (issue #29): the funding card a direct job used (id + last four, never a number), the
    # usable cards of its last pre-check ("id:last4,..."), and when it first waited for a card
    card_id: Mapped[str | None] = mapped_column(String(64))
    card_last4: Mapped[str | None] = mapped_column(String(4))
    card_candidates: Mapped[str | None] = mapped_column(String(120))  # 0038: "id:last4:cents"
    card_wait_since: Mapped[datetime | None]
    # the card the VENDOR reports as paying (card_id above stays the one we sent), when the
    # candidates were checked, and the re-keyed attempt counter (0 = the first key)
    used_card_id: Mapped[str | None] = mapped_column(String(20))
    used_last4: Mapped[str | None] = mapped_column(String(4))
    card_candidates_at: Mapped[datetime | None]
    card_attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 0042 (ADR-055): the open sequence of a zzshu dedicated card and the issuer asked and not yet
    # known to have opened nothing
    card_open_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    card_open_issuer: Mapped[str | None] = mapped_column(String(32))
    # 0047 (ADR-066): a dedicated card that was frozen instead of deleted may be deleted from this
    # moment on (NULL = nothing to look after: deleted, or no dedicated card)
    card_hold_until: Mapped[datetime | None]
    # 0038 (ADR-048): the top-up (USD) planned for the picked card before the order
    fund_amount: Mapped[Decimal | None] = mapped_column(AMOUNT)
    fund_key: Mapped[str | None] = mapped_column(String(80))
    # 0034 (issue #30): vendor state, staff timeline and step times (see the migration docstring)
    progress: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ProcurementFunding(Base):
    """One automatic top-up of a direct job's funding card (migration 0038, ADR-048). No card
    number: the vendor card id and the USD amount only."""

    __tablename__ = "procurement_fundings"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("procurement_jobs.id"))
    order_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(String(8), default="recharge")
    card_id: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    state: Mapped[str] = mapped_column(String(8), default="planned")
    idem_key: Mapped[str] = mapped_column(String(80), unique=True)
    error: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ProcurementCredential(Base):
    """A buyer's account session for ``upstream_direct``, SEALED with the procurement public key
    (migration 0029). ``blob`` and ``kid`` are readable by ``app_procurement`` only: the API role
    has INSERT and column-level SELECT of the non-secret columns, so it can never read it back."""

    __tablename__ = "procurement_credentials"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), unique=True)
    product: Mapped[str] = mapped_column(String(8))
    kid: Mapped[str] = mapped_column(String(64))
    blob: Mapped[bytes] = mapped_column(LargeBinary)
    email_masked: Mapped[str | None] = mapped_column(String(64))
    # the buyer agreed that support may see this session if the top-up fails (migration 0036)
    share_with_support: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()


class SupportSession(Base):
    """A consented buyer session kept for support after a direct order went to staff or failed
    (migration 0036): the SAME sealed blob as ``ProcurementCredential`` (AAD = tenant + order id),
    openable by procurement only, swept after the support window. ``blob`` / ``kid`` are never
    readable by the API role."""

    __tablename__ = "support_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), unique=True)
    product: Mapped[str] = mapped_column(String(8))
    kid: Mapped[str] = mapped_column(String(64), deferred=True)
    blob: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    email_masked: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(48))
    revealed_count: Mapped[int] = mapped_column(Integer, default=0)
    last_revealed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created_at()


class HalfPriceCheck(Base):
    """A buyer's half-price eligibility check (migration 0032, issue #27). The session is sealed
    like ``ProcurementCredential`` and nulled by procurement after the one call that reads it;
    ``blob`` / ``kid`` are never readable by the API role. ``detail`` is the quote summary."""

    __tablename__ = "half_price_checks"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    variant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("product_variants.id"))
    method: Mapped[str] = mapped_column(String(16))
    vendor_product: Mapped[str] = mapped_column(String(8))
    plan: Mapped[str] = mapped_column(String(40))
    country: Mapped[str | None] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reason: Mapped[str | None] = mapped_column(String(48))
    detail: Mapped[dict[str, Any] | None]
    email_masked: Mapped[str | None] = mapped_column(String(64))
    # keyed HMAC of the checked account's identity (procurement computes and compares it; the API
    # role cannot read it)
    account_hmac: Mapped[str | None] = mapped_column(String(64), deferred=True)
    kid: Mapped[str | None] = mapped_column(String(64), deferred=True)
    blob: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"), unique=True)
    created_at: Mapped[datetime] = created_at()
    decided_at: Mapped[datetime | None]


class RedeemAttempt(Base):
    """One attempt through the public redemption proxy (migration 0035, issue #31). Holds a masked
    code, the keyed code fingerprint and a keyed hash of the client's /24 or /48: never a code, a
    token, a session or an address."""

    __tablename__ = "redeem_attempts"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    at: Mapped[datetime] = created_at()
    step: Mapped[str] = mapped_column(String(12))
    outcome: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(32))
    code_head: Mapped[str | None] = mapped_column(String(4))
    code_tail: Mapped[str | None] = mapped_column(String(4))
    code_fp: Mapped[str | None] = mapped_column(String(64))
    plan: Mapped[str | None] = mapped_column(String(40))
    ip_hash: Mapped[str | None] = mapped_column(String(32))


class SupplierWebhookEvent(Base):
    """Verified supplier webhook (table ``supplier_events``); card numbers masked, no OTP."""

    __tablename__ = "supplier_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"))
    dedup_key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    received_at: Mapped[datetime] = created_at()
    processed_at: Mapped[datetime | None]


class SupplierLedgerEntry(Base):
    """Supplier cost ledger: ``balance_change`` rows only (review-v12 §6)."""

    __tablename__ = "supplier_ledger"

    id: Mapped[uuid.UUID] = uuid_pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"))
    external_id: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(48))
    amount: Mapped[Decimal] = mapped_column(AMOUNT)
    currency: Mapped[str] = mapped_column(String(3))
    balance_after: Mapped[Decimal | None] = mapped_column(AMOUNT)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("procurement_jobs.id"))
    ref_id: Mapped[str | None] = mapped_column(String(64))
    card_mask: Mapped[str | None] = mapped_column(String(24))
    card_id: Mapped[str | None] = mapped_column(String(64))  # 0028: vendor card id of card rows
    occurred_at: Mapped[datetime]
    created_at: Mapped[datetime] = created_at()
