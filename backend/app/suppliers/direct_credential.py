"""Offline validation of the account session a buyer supplies for ``upstream_direct``.

Pure: no network, no logging, no I/O. It runs at checkout (before anything is sealed) and again in
the adapter just before a send. ``DirectCredential.canonical`` is the credential itself: it is
excluded from ``repr`` and may only be sealed or forwarded to the supplier, never logged, audited
or stored in plaintext. Error codes are stable machine strings (they map to i18n keys) and never
contain input text.

Products (the vendor's closed list, review-v12 §18): ``gpt`` (the ``chatgpt.com/api/auth/session``
document, checked by :mod:`app.suppliers.gpt_session`), ``claude`` (an ``sk-ant-`` session key),
``grok`` (the ``sso`` cookie: ``eyJ...`` or text containing ``sso=``) and ``gemini`` (Google One AI,
vendor §6.18.0.2: a Google login-cookie export, a Google account login, or the legacy refresh
token). The JWT / key / cookie contents are never verified here: the supplier's preflight is the
truth.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from app.suppliers.gpt_session import MAX_SESSION_BYTES, GptSessionError, parse_gpt_session

# ENUM LOCK (vendor pitfall 1: an unknown ``product`` is silently turned into ``gpt`` and CHARGED).
# Only these literals are ever sent, always explicitly, validated on this side. ONE definition,
# used as the request type AND as the runtime tuple, so a product can no longer be added to one
# copy of the list and forgotten in another (which is how a Gemini order becomes a charged GPT one).
DirectProduct = Literal["gpt", "claude", "grok", "gemini"]
DIRECT_PRODUCTS: tuple[str, ...] = get_args(DirectProduct)
MIN_CREDENTIAL_CHARS = 8

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CLAUDE = re.compile(r"^sk-ant-[A-Za-z0-9_\-=.%]{16,4096}$")
_GROK_JWT = re.compile(r"^eyJ[A-Za-z0-9_\-=.]{20,8192}$")
_GROK_COOKIE = re.compile(r"^[\x20-\x7e]{12,8192}$")

# ---- Gemini / Google One AI (vendor §6.18.0.2)
# The vendor accepts up to 256 KB of credential; ours stays at ``MAX_SESSION_BYTES`` (64 KB), which
# is where the checkout schema and the sealed blob are already bounded. A cookie export limited to
# Google's own domains is a few KB, so the lower cap is not a practical limit.
# A cookie export must carry at least one of these session cookies (vendor's list).
GOOGLE_COOKIE_NAMES: tuple[str, ...] = (
    "SID",
    "SAPISID",
    "APISID",
    "__Secure-1PSID",
    "__Secure-3PSID",
    "__Secure-1PAPISID",
)
# ... and a raw ``Cookie:`` string must name one of these two (the vendor's own markers)
_RAW_COOKIE_MARKERS = ("__Secure-1PSID=", "SAPISID=")
_GOOGLE_REFRESH = re.compile(r"^1//[A-Za-z0-9_\-./+=]{16,4096}$")  # legacy, still accepted
_LOGIN_SEP = "----"  # ``email----password`` or ``email----password----TOTP``
_LOGIN_MAX_PARTS = 3
_EMAIL = re.compile(r"^[^@\s,;:\"']{1,64}@[A-Za-z0-9][A-Za-z0-9.-]{1,120}\.[A-Za-z]{2,24}$")
_MAX_COOKIE_ROWS = 2000


class CredentialError(ValueError):
    """``code`` is a stable machine code; it never contains input text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DirectCredential:
    product: str
    email_masked: str | None  # only the ChatGPT session names the account; never the full e-mail
    canonical: str = field(repr=False)


def validate_credential(product: str, raw: object) -> DirectCredential:
    """Check ``raw`` for ``product``; raises :class:`CredentialError`. Size, charset, shape only."""
    if product not in DIRECT_PRODUCTS:
        raise CredentialError("unsupported_product")
    if not isinstance(raw, str):
        raise CredentialError("invalid_format")
    if len(raw.encode("utf-8", "replace")) > MAX_SESSION_BYTES:
        raise CredentialError("too_large")
    text = raw.strip()
    if len(text) < MIN_CREDENTIAL_CHARS:
        raise CredentialError("too_short")
    if _CONTROL.search(text):
        raise CredentialError("invalid_format")
    if product == "gpt":
        try:
            parsed = parse_gpt_session(text)
        except GptSessionError as exc:
            raise CredentialError(exc.code) from None
        return DirectCredential("gpt", parsed.email_masked, parsed.canonical)
    if product == "claude":
        if not _CLAUDE.fullmatch(text):
            raise CredentialError("invalid_format")
        return DirectCredential("claude", None, text)
    if product == "gemini":
        return _gemini(text)
    if not (_GROK_JWT.fullmatch(text) or ("sso=" in text and _GROK_COOKIE.fullmatch(text))):
        raise CredentialError("invalid_format")
    return DirectCredential("grok", None, text)


def _gemini(text: str) -> DirectCredential:
    """Google One AI (vendor §6.18.0.2). Four accepted forms, shape only:

    1. a browser cookie export: ``{"cookies": [...]}`` or a bare cookie array, carrying at least
       one of :data:`GOOGLE_COOKIE_NAMES`;
    2. a Google account login: ``email----password`` (``----TOTP`` when 2FA is on) or
       ``{"email": ..., "password": ...}`` - the only forms that name the account, so the only
       ones that yield a mask;
    3. a raw ``Cookie:`` string containing ``__Secure-1PSID=`` or ``SAPISID=``;
    4. the legacy Google refresh token ``1//...``.
    """
    if text[0] in "{[":
        return _gemini_json(text)
    if text.startswith("1//"):
        if not _GOOGLE_REFRESH.fullmatch(text):
            raise CredentialError("invalid_format")
        return DirectCredential("gemini", None, text)
    if _LOGIN_SEP in text:
        return _gemini_login(text)
    if any(marker in text for marker in _RAW_COOKIE_MARKERS):
        if not _GROK_COOKIE.fullmatch(text):  # same bound: one printable single-line Cookie header
            raise CredentialError("invalid_format")
        return DirectCredential("gemini", None, text)
    raise CredentialError("missing_google_cookie")


def _gemini_json(text: str) -> DirectCredential:
    try:
        data: Any = json.loads(text)
    except ValueError:
        raise CredentialError("invalid_format") from None
    if isinstance(data, Mapping) and ("password" in data or "email" in data):
        email, password = data.get("email"), data.get("password")
        if not isinstance(email, str) or not _EMAIL.fullmatch(email.strip()):
            raise CredentialError("invalid_format")
        if not isinstance(password, str) or not password.strip():
            raise CredentialError("invalid_format")
        return DirectCredential("gemini", mask_email(email.strip()), text)
    rows = data.get("cookies") if isinstance(data, Mapping) else data
    if not isinstance(rows, list) or not rows or len(rows) > _MAX_COOKIE_ROWS:
        raise CredentialError("invalid_format")
    names = {
        row["name"] for row in rows if isinstance(row, Mapping) and isinstance(row.get("name"), str)
    }
    if not names:
        raise CredentialError("invalid_format")
    if names.isdisjoint(GOOGLE_COOKIE_NAMES):
        # the export is readable but holds no Google session cookie: usually the wrong site, or
        # the buyer exported before signing in
        raise CredentialError("missing_google_cookie")
    return DirectCredential("gemini", None, text)  # a cookie export never names the account


def _gemini_login(text: str) -> DirectCredential:
    parts = text.split(_LOGIN_SEP)
    if not 2 <= len(parts) <= _LOGIN_MAX_PARTS:
        raise CredentialError("invalid_format")
    email = parts[0].strip()
    if not _EMAIL.fullmatch(email) or not all(p.strip() for p in parts[1:]):
        raise CredentialError("invalid_format")
    return DirectCredential("gemini", mask_email(email), text)


def mask_email(value: object) -> str | None:
    """``u***@example.com`` from whatever the supplier reports (already masked is kept short)."""
    if not isinstance(value, str) or "@" not in value:
        return None
    local, _, domain = value.strip().partition("@")
    if not local or not domain or len(domain) > 120:
        return None
    return f"{local[:1]}***@{domain}"[:64]


__all__ = [
    "DIRECT_PRODUCTS",
    "GOOGLE_COOKIE_NAMES",
    "CredentialError",
    "DirectCredential",
    "DirectProduct",
    "mask_email",
    "validate_credential",
]
