"""Gemini / Google One AI on the direct engine (vendor §6.18.0.2).

Pure unit tests: credential shapes, the offer parameters an order is allowed to carry, and the
per-region price the preflight reports. Nothing here touches a database or the network - the point
of these three layers is that a wrong product, region or credential is refused BEFORE any money
can move, which is also why the ENUM LOCK is asserted here and not only in review.
"""

from __future__ import annotations

import json
from typing import get_args

import pytest

from app.core import costmodel as cm
from app.suppliers.base import OfferSpec
from app.suppliers.direct_credential import (
    DIRECT_PRODUCTS,
    CredentialError,
    DirectProduct,
    validate_credential,
)
from app.suppliers.zovocard import direct as dr
from app.suppliers.zovocard.cardpool import PRODUCTS as CARD_POOL_PRODUCTS
from app.suppliers.zovocard.errors import TABLE
from app.suppliers.zovocard.supplier import DIRECT_PRODUCTS as SUPPLIER_PRODUCTS

COOKIE_EXPORT = json.dumps(
    {
        "cookies": [
            {"name": "NID", "value": "x" * 40, "domain": ".google.com"},
            {"name": "__Secure-1PSID", "value": "y" * 60, "domain": ".google.com"},
        ]
    }
)


def offer(**params: object) -> OfferSpec:
    base = {"product": "gemini", "plan": "ai_pro_monthly", "card_id": 4242}
    return OfferSpec(kind="direct", params={**base, **params})


# --------------------------------------------------------------- the enum lock, in every copy
def test_gemini_is_in_every_product_enum() -> None:
    """The vendor's product list is the lock of pitfall 1: an unknown product is silently charged
    as ``gpt``. It is defined once (as a ``Literal`` and the tuple derived from it) and re-exported,
    and the cost model - which must stay free of supplier imports - keeps its own copy, so that one
    is checked against the source here rather than by review."""
    assert DIRECT_PRODUCTS == get_args(DirectProduct)
    assert SUPPLIER_PRODUCTS is DIRECT_PRODUCTS  # re-export, never a second list
    assert CARD_POOL_PRODUCTS is DIRECT_PRODUCTS
    assert set(cm.DIRECT_PRODUCTS) == set(DIRECT_PRODUCTS)
    assert "gemini" in DIRECT_PRODUCTS
    assert cm.DEFAULTS["service_fee_direct"]["gemini"] == "0"  # vendor: no service fee


# --------------------------------------------------------------- credential shapes
@pytest.mark.parametrize(
    "raw",
    [
        COOKIE_EXPORT,
        json.dumps([{"name": "SAPISID", "value": "z" * 40}]),  # a bare cookie array
        '{"email": "buyer@gmail.com", "password": "pw-12345"}',
        "buyer@gmail.com----pw-12345",
        "buyer@gmail.com----pw-12345----JBSWY3DPEHPK3PXP",  # with a TOTP secret
        "__Secure-1PSID=" + "q" * 60 + "; NID=abc",  # a raw Cookie header
        "1//" + "0" * 40,  # the legacy Google refresh token
    ],
)
def test_accepted_gemini_credentials(raw: str) -> None:
    checked = validate_credential("gemini", raw)
    assert checked.product == "gemini"
    assert checked.canonical == raw  # exactly what the vendor is sent, never reshaped


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (json.dumps({"cookies": [{"name": "NID", "value": "x" * 40}]}), "missing_google_cookie"),
        ("Cookie: NID=abc; OTZ=def", "missing_google_cookie"),  # Google, but not signed in
        ('{"cookies": [{"name": "__Secure-1PSID"', "invalid_format"),  # cut off while copying
        ('{"cookies": []}', "invalid_format"),
        ('{"email": "buyer@gmail.com"}', "invalid_format"),  # no password
        ("notanemail----pw-12345", "invalid_format"),
        ("buyer@gmail.com----", "invalid_format"),  # empty password
        ("buyer@gmail.com----pw----totp----extra", "invalid_format"),
        ("1//short", "invalid_format"),
        ("short", "too_short"),
        ("x" * 200, "missing_google_cookie"),  # long, but no form the vendor accepts
    ],
)
def test_refused_gemini_credentials(raw: str, code: str) -> None:
    with pytest.raises(CredentialError) as exc:
        validate_credential("gemini", raw)
    assert exc.value.code == code


def test_only_a_login_names_the_account() -> None:
    """A cookie export carries no e-mail, so there is nothing to mask; a login does. The mask is
    what the order page shows and what a re-pasted credential is compared against."""
    assert validate_credential("gemini", COOKIE_EXPORT).email_masked is None
    assert validate_credential("gemini", "buyer@gmail.com----pw-12345").email_masked == (
        "b***@gmail.com"
    )


def test_a_google_cookie_is_not_a_chatgpt_session() -> None:
    """The products do not overlap: the same text is refused for another product."""
    with pytest.raises(CredentialError):
        validate_credential("gpt", COOKIE_EXPORT)
    with pytest.raises(CredentialError):
        validate_credential("claude", COOKIE_EXPORT)


# --------------------------------------------------------------- offer parameters
def test_region_defaults_to_us_and_the_currency_is_always_usd() -> None:
    spec = dr.direct_spec(offer())
    assert spec is not None
    # the vendor's default is US; pinning it means the region is checked against the vendor's own
    # payment_regions rather than assumed
    assert (spec.country, spec.currency) == ("US", "USD")


def test_japan_is_booked_in_usd_even_though_the_card_is_charged_in_yen() -> None:
    spec = dr.direct_spec(offer(payment_country="JP", payment_currency="USD"))
    assert spec is not None
    assert (spec.country, spec.currency) == ("JP", "USD")
    # the vendor ignores a payment_currency on a Gemini order: JPY must never be what we send
    spec_default = dr.direct_spec(offer(payment_country="JP"))
    assert spec_default is not None and spec_default.currency == "USD"


@pytest.mark.parametrize(
    "params",
    [
        {"payment_country": "PH"},  # US / JP only
        {"payment_country": "jp"},  # the vendor's enum is upper case
        {"payment_country": "JP", "payment_currency": "JPY"},  # the order is never booked in JPY
        {"plan": "ai_pro_monthly_renew"},  # a renewal key is never a sale
        {"plan": "AI_PRO_MONTHLY"},
        {"product": "google"},  # not in the enum: refused before any call
    ],
)
def test_refused_gemini_offers(params: object) -> None:
    assert dr.direct_spec(offer(**params)) is None  # type: ignore[arg-type]


def test_the_preflight_names_the_product() -> None:
    """§6.18.3: ``product`` is optional and defaults to ``gpt``. Without it the vendor would check
    a Google cookie as if it were a ChatGPT session and report the account as unusable."""
    spec = dr.direct_spec(offer(payment_country="JP"))
    assert spec is not None
    body = dr.preflight_body(spec, "cookie-json")
    assert body["product"] == "gemini"
    assert body["payment_country"] == "JP" and body["payment_currency"] == "USD"


def test_a_rejected_google_login_is_a_credential_problem_not_a_retry() -> None:
    assert "GEMINI_CREDENTIAL_INVALID" in dr.SESSION_REJECTED_CODES
    assert TABLE[(None, "GEMINI_CREDENTIAL_INVALID")].outcome.name == "FATAL"
    # the check being down says nothing about the account: the job waits instead of ordering
    assert TABLE[(None, "GEMINI_PREFLIGHT_UNAVAILABLE")].outcome.name == "UNAVAILABLE"


# --------------------------------------------------------------- the preflight's own prices
def _preflight(**over: object) -> dr.Preflight:
    data = {
        "email": "buyer@gmail.com",
        "currentPlan": "free",
        "quotes": None,
        "gemini_prices": [
            {
                "plan": "ai_pro_monthly",
                "currency": "JPY",
                "amount_micros": 2_900_000_000,
                "period": "monthly",
            },
            {
                "plan": "ai_plus_monthly",
                "currency": "JPY",
                "amount_micros": 725_000_000,
                "intro_amount_micros": 100_000_000,
                "period": "monthly",
            },
        ],
        **over,
    }
    pf = dr.parse_preflight(data, lambda _v: None)
    assert pf is not None
    return pf


def test_gemini_prices_become_quotes_in_local_money() -> None:
    """Gemini prices the account under ``gemini_prices[]`` instead of ``quotes{}``, in micros of
    the region's own currency. The adapter bounds an order against this, so the exponent has to be
    6 or the check would be off by four orders of magnitude."""
    pf = _preflight()
    assert pf.quotes["ai_pro_monthly"] == (2_900_000_000, "JPY", 6)
    assert pf.account_mask == "b***@gmail.com"


def test_an_intro_price_is_what_the_first_period_costs() -> None:
    """The vendor cancels the renewal itself, so the first period IS the whole purchase."""
    assert _preflight().quotes["ai_plus_monthly"] == (100_000_000, "JPY", 6)


def test_a_real_quote_wins_over_a_gemini_price() -> None:
    pf = _preflight(
        quotes={"ai_pro_monthly": {"amountMinor": 1999, "currency": "USD", "minorUnitExponent": 2}}
    )
    assert pf.quotes["ai_pro_monthly"] == (1999, "USD", 2)


@pytest.mark.parametrize(
    "row",
    [
        {"plan": "ai_pro_monthly", "currency": "JPY"},  # no amount at all
        {"plan": "ai_pro_monthly", "currency": "JPY", "amount_micros": -1},
        {"plan": "ai_pro_monthly", "currency": "JPY", "amount_micros": True},
        {"plan": "ai_pro_monthly", "currency": "JPYEN", "amount_micros": 1},  # not a code
        {"plan": "AI PRO", "currency": "JPY", "amount_micros": 1},
        {"currency": "JPY", "amount_micros": 1},
    ],
)
def test_an_unreadable_price_is_dropped_not_guessed(row: dict[str, object]) -> None:
    """No price means ``quote_missing`` upstream, which refuses the order before any charge. A
    half-read price would be worse than none: it is what the cost bound is checked against."""
    pf = dr.parse_preflight({"gemini_prices": [row]}, lambda _v: None)
    assert pf is not None and pf.quotes == {}


# ------------------------------------------------- a source may only sell the region it pays in


@pytest.mark.parametrize(
    ("product", "region", "matches"),
    [
        # Gemini is priced per region (JP ~ USD 18.47 vs US 19.99 for AI Pro), so a source that
        # names no country - the vendor then charges in the US - must not sell the JP variant:
        # at the JP price with the US cost, Ultra 20TB JP would sell below cost.
        ("gemini", "US", True),
        ("gemini", "JP", False),
        # GPT: unchanged, the five-region product this rule was written for
        ("gpt", "US", True),
        ("gpt", "JP", False),
        # Grok / Claude are USD everywhere: the region is a label, not a price
        ("grok", "JP", True),
        ("claude", "JP", True),
    ],
)
def test_a_source_without_a_country_only_sells_the_region_it_pays_in(
    product: str, region: str, matches: bool
) -> None:
    from app.modules.catalog.regions import source_matches_options

    params = {"product": product, "plan": "p1"}
    assert source_matches_options(params, {"plan": "p1", "region": region}) is matches
    # with the country named it is simply compared, for every product
    assert source_matches_options(
        {**params, "payment_country": region}, {"plan": "p1", "region": region}
    )
    assert not source_matches_options(
        {**params, "payment_country": "PH"}, {"plan": "p1", "region": region}
    )


def test_the_region_priced_products_are_the_ones_with_per_region_prices() -> None:
    """The guard above reads this tuple; a product added to it without per-region prices would
    refuse perfectly good sources, and one left out would sell the wrong region's price."""
    assert dr.REGIONAL_PRODUCTS == ("gpt", "gemini")
    assert set(dr.REGIONAL_PRODUCTS) <= set(DIRECT_PRODUCTS)
