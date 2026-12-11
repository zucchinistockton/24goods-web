from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.i18n import SUPPORTED as SUPPORTED_LANGS
from app.modules.inventory.service import end_of_day
from app.modules.payments.channels import LABELS as CHANNEL_LABELS

_FILE_URL = re.compile(
    r"^/api/v1/files/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
LOCALES = ("en", "zh-CN")


def _i18n(value: dict[str, str], *, max_len: int, required: bool) -> dict[str, str]:
    unknown = set(value) - set(LOCALES)
    if unknown:
        raise ValueError("only 'en' and 'zh-CN' keys are allowed")
    out = {k: (value.get(k) or "").strip() for k in LOCALES}
    if required and not out["en"]:
        raise ValueError("'en' is required")
    if any(len(v) > max_len for v in out.values()):
        raise ValueError(f"at most {max_len} characters")
    return out


def _images(value: list[str]) -> list[str]:
    if len(value) > 10:
        raise ValueError("at most 10 images")
    for url in value:
        if not _FILE_URL.match(url):
            raise ValueError("images must be uploaded file URLs")
    return value


def _source_url(value: str | None) -> str | None:
    """http(s) URL, at most 1000 characters, or None (staff-only field)."""
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    if len(v) > 1000 or any(ord(c) < 32 or ord(c) == 127 or c.isspace() for c in v):
        raise ValueError("source_url must be at most 1000 characters without whitespace")
    if not v.lower().startswith(("https://", "http://")):
        raise ValueError("source_url must be an http(s) URL")
    return v


SEPARATORS = ("----", "|", ",", "\t", ":")


def _redeem_url(value: str | None) -> str | None:
    """https URL (or a site-relative path), at most 500 characters."""
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    if len(v) > 500 or any(ord(c) < 32 or ord(c) == 127 or c.isspace() for c in v):
        raise ValueError("redeem_url must be at most 500 characters without whitespace")
    lowered = v.lower()
    if lowered.startswith("https://"):
        host = v[8:].split("/", 1)[0]
        if not host or "@" in host:
            raise ValueError("redeem_url must be a valid https URL")
        return v
    if v.startswith("/") and not v.startswith("//"):
        return v
    raise ValueError("redeem_url must be https:// or a relative path")


def _separator(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in SEPARATORS:
        raise ValueError("delivery_separator must be one of ---- | , tab :")
    return value


def _format(value: str | None) -> str | None:
    if value is None:
        return None
    v = value.strip()
    if len(v) > 500 or any(ord(c) < 32 for c in v):
        raise ValueError("delivery_format must be at most 500 printable characters")
    return v or None


def _pay_channels(value: list[str] | None) -> list[str] | None:
    """Payment channels a product may be paid with (ADR-063): known ids, de-duplicated, in the
    channels' display order; ``[]`` / ``None`` = every channel the shop has switched on."""
    if not value:
        return None
    unknown = set(value) - set(CHANNEL_LABELS)
    if unknown:
        raise ValueError("pay_channels: unknown payment channel")
    return [cid for cid in CHANNEL_LABELS if cid in set(value)]


def _format_i18n(value: dict[str, str] | None) -> dict[str, str] | None:
    """Delivery labels per locale (ADR-061), each checked like ``delivery_format``; empty entries
    are dropped, so ``{}`` clears the map."""
    if value is None:
        return None
    out: dict[str, str] = {}
    for lang, text in value.items():
        if lang not in SUPPORTED_LANGS:
            raise ValueError("delivery_format_i18n accepts en and zh-CN only")
        f = _format(text)
        if f:
            out[lang] = f
    return out


class BuyerInputConfig(BaseModel):
    """products.buyer_input: the "Order information" popup (docs/review-v4.md §4)."""

    enabled: bool = False
    required: bool = True
    multiline: bool = True
    max_len: int = Field(2000, ge=1, le=4000)
    title_i18n: dict[str, str] = Field(default_factory=dict)
    prompt_i18n: dict[str, str] = Field(default_factory=dict)
    placeholder_i18n: dict[str, str] = Field(default_factory=dict)

    @field_validator("title_i18n", "prompt_i18n", "placeholder_i18n")
    @classmethod
    def _texts(cls, v: dict[str, str]) -> dict[str, str]:
        return _i18n(v, max_len=1000, required=False)


class SubscriptionConfig(BaseModel):
    """Monthly (or fixed-length) billed service; drives sync_subscriptions + reminders."""

    period_policy: Literal["calendar_month", "fixed_days"] = "calendar_month"
    period_days: int = Field(30, ge=1, le=366)
    grace_days: int = Field(0, ge=0, le=30)
    email_reminders: bool = True
    telegram_reminders: bool = True


class PreorderIn(BaseModel):
    """Pre-order window (U10): delivered within ``min_days``..``max_days`` after payment."""

    model_config = ConfigDict(extra="forbid")
    min_days: int = Field(1, ge=0, le=60)
    max_days: int = Field(3, ge=1, le=60)
    ends_at: datetime | None = None
    note: dict[str, str] = Field(default_factory=dict)

    @field_validator("note")
    @classmethod
    def _note(cls, v: dict[str, str]) -> dict[str, str]:
        if set(v) - {"en", "zh-CN"} or any(len(x) > 200 for x in v.values()):
            raise ValueError("note: en / zh-CN, 200 characters each at most")
        return v


class ProductIn(BaseModel):
    title_i18n: dict[str, str]
    description_i18n: dict[str, str] = Field(default_factory=dict)
    images: list[str] = Field(default_factory=list)
    price: str = Field(max_length=20)
    floor_price: str = Field("0", max_length=20)
    currency: Literal["CNY"] = "CNY"
    delivery_mode: Literal[
        "auto_card", "manual", "upstream_cdk", "upstream_vcc", "upstream_direct", "upstream_sms"
    ]
    category: str
    status: Literal["active", "draft"] = "active"
    delivery_format: str | None = None
    delivery_format_i18n: dict[str, str] = Field(default_factory=dict)
    delivery_separator: str = "----"
    pay_channels: list[str] | None = Field(None, max_length=32)  # None = every enabled channel
    redeem_url: str | None = None
    usage_i18n: dict[str, str] = Field(default_factory=dict)
    after_sales_hours: int | None = Field(None, ge=0, le=8760)
    after_sales_months: int | None = Field(None, ge=1, le=12)
    subscription: SubscriptionConfig | None = None
    group_sort: int = Field(0, ge=-1000, le=1000)
    buyer_input: BuyerInputConfig | None = None
    # v5 (staff-only fields except the ETA): manual delivery promise, import/middleman data
    delivery_eta_hours: int | None = Field(None, ge=1, le=720)
    cost_minor: int | None = Field(None, ge=0, le=10**12)
    source_url: str | None = None
    # v5.2: manual stock; omitted on a manual product = 1, explicit null = unlimited
    manual_stock: int | None = Field(None, ge=0, le=10**6)
    preorder: PreorderIn | None = None

    @field_validator("source_url")
    @classmethod
    def _su(cls, v: str | None) -> str | None:
        return _source_url(v)

    @field_validator("delivery_format")
    @classmethod
    def _df(cls, v: str | None) -> str | None:
        return _format(v)

    @field_validator("delivery_format_i18n")
    @classmethod
    def _dfi(cls, v: dict[str, str]) -> dict[str, str]:
        return _format_i18n(v) or {}

    @field_validator("pay_channels")
    @classmethod
    def _pc(cls, v: list[str] | None) -> list[str] | None:
        return _pay_channels(v)

    @field_validator("delivery_separator")
    @classmethod
    def _ds(cls, v: str) -> str:
        return _separator(v) or "----"

    @field_validator("redeem_url")
    @classmethod
    def _ru(cls, v: str | None) -> str | None:
        return _redeem_url(v)

    @field_validator("usage_i18n")
    @classmethod
    def _u(cls, v: dict[str, str]) -> dict[str, str]:
        return _i18n(v, max_len=5000, required=False)

    @field_validator("title_i18n")
    @classmethod
    def _t(cls, v: dict[str, str]) -> dict[str, str]:
        return _i18n(v, max_len=200, required=True)

    @field_validator("description_i18n")
    @classmethod
    def _d(cls, v: dict[str, str]) -> dict[str, str]:
        return _i18n(v, max_len=5000, required=False)

    @field_validator("images")
    @classmethod
    def _i(cls, v: list[str]) -> list[str]:
        return _images(v)


class VariantOptions(BaseModel):
    """issue #27: the plan x region attributes of a variant (both required, nothing else)."""

    model_config = ConfigDict(extra="forbid")
    plan: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    region: str = Field(pattern=r"^[A-Z]{2}$")


class VariantIn(BaseModel):
    """v11 W1: one purchasable SKU. NULL term fields inherit the product's."""

    name_i18n: dict[str, str]
    price: str = Field(max_length=20)
    floor_price: str = Field("0", max_length=20)
    # manual products: NULL = unlimited (auto-card stock is counted from imported cards)
    manual_stock: int | None = Field(None, ge=0, le=10**6)
    sort: int = Field(0, ge=-1000, le=1000)
    status: Literal["active", "archived"] = "active"
    after_sales_hours: int | None = Field(None, ge=0, le=8760)
    after_sales_months: int | None = Field(None, ge=1, le=12)
    subscription: SubscriptionConfig | None = None
    options: VariantOptions | None = None

    @field_validator("name_i18n")
    @classmethod
    def _n(cls, v: dict[str, str]) -> dict[str, str]:
        out = _i18n(v, max_len=120, required=True)
        out["zh-CN"] = out["zh-CN"] or out["en"]
        return out


class VariantPatch(BaseModel):
    name_i18n: dict[str, str] | None = None
    price: str | None = Field(None, max_length=20)
    floor_price: str | None = Field(None, max_length=20)
    manual_stock: int | None = Field(None, ge=0, le=10**6)
    sort: int | None = Field(None, ge=-1000, le=1000)
    status: Literal["active", "archived"] | None = None
    after_sales_hours: int | None = Field(None, ge=0, le=8760)
    after_sales_months: int | None = Field(None, ge=1, le=12)
    subscription: SubscriptionConfig | None = None
    options: VariantOptions | None = None  # explicit null clears

    @field_validator("name_i18n")
    @classmethod
    def _n(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is None:
            return None
        out = _i18n(v, max_len=120, required=True)
        out["zh-CN"] = out["zh-CN"] or out["en"]
        return out


class ProductPatch(BaseModel):
    title_i18n: dict[str, str] | None = None
    description_i18n: dict[str, str] | None = None
    images: list[str] | None = None
    price: str | None = Field(None, max_length=20)
    floor_price: str | None = Field(None, max_length=20)
    delivery_mode: (
        Literal[
            "auto_card", "manual", "upstream_cdk", "upstream_vcc", "upstream_direct", "upstream_sms"
        ]
        | None
    ) = None
    category: str | None = None
    status: Literal["active", "draft"] | None = None
    delivery_format: str | None = None
    delivery_format_i18n: dict[str, str] | None = None  # {} clears it
    pay_channels: list[str] | None = Field(None, max_length=32)  # null / [] = every channel
    delivery_separator: str | None = None
    redeem_url: str | None = None
    usage_i18n: dict[str, str] | None = None
    after_sales_hours: int | None = Field(None, ge=0, le=8760)
    after_sales_months: int | None = Field(None, ge=1, le=12)
    subscription: SubscriptionConfig | None = None
    group_sort: int | None = Field(None, ge=-1000, le=1000)
    buyer_input: BuyerInputConfig | None = None  # explicit null clears the popup
    delivery_eta_hours: int | None = Field(None, ge=1, le=720)  # explicit null = tenant default
    cost_minor: int | None = Field(None, ge=0, le=10**12)
    source_url: str | None = None
    manual_stock: int | None = Field(None, ge=0, le=10**6)  # explicit null = unlimited
    preorder: PreorderIn | None = None  # explicit null = not a pre-order

    @field_validator("source_url")
    @classmethod
    def _su(cls, v: str | None) -> str | None:
        return _source_url(v)

    @field_validator("delivery_format")
    @classmethod
    def _df(cls, v: str | None) -> str | None:
        return _format(v)

    @field_validator("delivery_format_i18n")
    @classmethod
    def _dfi(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _format_i18n(v)

    @field_validator("pay_channels")
    @classmethod
    def _pc(cls, v: list[str] | None) -> list[str] | None:
        return _pay_channels(v)

    @field_validator("delivery_separator")
    @classmethod
    def _ds(cls, v: str | None) -> str | None:
        return _separator(v)

    @field_validator("redeem_url")
    @classmethod
    def _ru(cls, v: str | None) -> str | None:
        return _redeem_url(v)

    @field_validator("usage_i18n")
    @classmethod
    def _u(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return None if v is None else _i18n(v, max_len=5000, required=False)

    @field_validator("title_i18n")
    @classmethod
    def _t(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return None if v is None else _i18n(v, max_len=200, required=True)

    @field_validator("description_i18n")
    @classmethod
    def _d(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return None if v is None else _i18n(v, max_len=5000, required=False)

    @field_validator("images")
    @classmethod
    def _i(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _images(v)


class CardsAssignVariantIn(BaseModel):
    """v11: move available product-level cards into a variant; ``count`` None = all of them."""

    variant_id: uuid.UUID
    count: int | None = Field(None, ge=1, le=100_000)


class CardsImportIn(BaseModel):
    lines: str = Field(max_length=2_000_000)
    variant_id: uuid.UUID | None = None  # required when the product has active variants
    note: str | None = Field(None, max_length=200)
    # ISO datetime, or a bare YYYY-MM-DD = valid through that day (UTC); stored as a datetime
    expires_at: datetime | None = None

    @field_validator("note")
    @classmethod
    def _note(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        return v or None

    @field_validator("expires_at", mode="before")
    @classmethod
    def _exp(cls, v: object) -> datetime | None:
        if v is None or v == "":
            return None
        if isinstance(v, str):
            try:
                if len(v) == 10:
                    out = end_of_day(date.fromisoformat(v))
                else:
                    out = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("expires_at must be an ISO date or datetime") from None
        elif isinstance(v, datetime):
            out = v
        else:
            raise ValueError("expires_at must be an ISO date or datetime")
        if out.tzinfo is None:
            out = out.replace(tzinfo=timezone.utc)
        if out <= datetime.now(timezone.utc):
            raise ValueError("expires_at must be in the future")
        return out


class CardsFindIn(BaseModel):
    lines: list[str] = Field(min_length=1, max_length=100)
    by: Literal["content", "first_field"]

    @field_validator("lines")
    @classmethod
    def _lines(cls, v: list[str]) -> list[str]:
        if any(len(x) > 600 for x in v):
            raise ValueError("line too long")
        return v


class CardsVoidIn(BaseModel):
    ids: list[uuid.UUID] | None = Field(None, max_length=1000)
    batch_id: uuid.UUID | None = None
    reason: str = Field(min_length=1, max_length=64)


class CardReplaceIn(BaseModel):
    code: str = Field(min_length=1, max_length=600)


class AgentStatusIn(BaseModel):
    status: Literal["online", "away", "on_hold", "offline"]
    message: str | None = Field(None, max_length=200)


class ReplyTemplateIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    body: str = Field(min_length=1, max_length=2000)
    shared: bool = False

    @field_validator("title", "body")
    @classmethod
    def _trim(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class BulkProductsIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["publish", "unpublish", "archive", "restore", "set_category"]
    category: str | None = Field(None, max_length=32)
