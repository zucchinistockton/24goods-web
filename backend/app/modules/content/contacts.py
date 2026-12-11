"""Fallback contact channels (owner 2026-12-11).

The Kesiv thread is normally the only way to reach us, which leaves a buyer stranded when an
order's placement fails. The owner keeps a short list of other platforms in the admin settings and
decides, per use, whether buyers see it:

* ``presales_enabled`` — shown in the chat before a sale.
* ``on_failure_enabled`` — sent into the thread, and shown on the order, when placement fails.

Public data by design (it is published on the site), so nothing here is masked. The channel list
is rendered by the client; only the *failure message* is composed server-side, because a system
message carries plain text the client cannot re-localize.
"""

from __future__ import annotations

from typing import Any

from app.core.i18n import pick
from app.core.settings_v5 import section

# Shown when the owner leaves `note_i18n` empty. Localized here (not in the client) because the
# failure path writes a chat message, which is stored as text in the buyer's language.
DEFAULT_NOTE = {
    "en": "You can also reach our team here:",
    "zh-CN": "你也可以通过以下方式联系我们：",
}
# Fallback label per kind, for a row the owner left unlabelled.
KIND_NAME = {
    "telegram": {"en": "Telegram", "zh-CN": "Telegram"},
    "whatsapp": {"en": "WhatsApp", "zh-CN": "WhatsApp"},
    "wechat": {"en": "WeChat", "zh-CN": "微信"},
    "qq": {"en": "QQ", "zh-CN": "QQ"},
    "line": {"en": "LINE", "zh-CN": "LINE"},
    "email": {"en": "Email", "zh-CN": "邮箱"},
    "discord": {"en": "Discord", "zh-CN": "Discord"},
    "phone": {"en": "Phone", "zh-CN": "电话"},
    "other": {"en": "Contact", "zh-CN": "联系方式"},
}
MAX_TEXT = 1500


def config(ts: dict[str, Any] | None) -> dict[str, Any]:
    return section(ts, "contacts")


def note(cfg: dict[str, Any], lang: str) -> str:
    return pick(cfg["note_i18n"], lang).strip() or DEFAULT_NOTE.get(lang, DEFAULT_NOTE["en"])


def public_view(ts: dict[str, Any] | None, lang: str) -> dict[str, Any]:
    """The `contacts` block of ``GET /site``. The list is withheld while both uses are off, so
    turning the feature off actually removes the data from the public payload."""
    cfg = config(ts)
    used = bool(cfg["presales_enabled"] or cfg["on_failure_enabled"])
    return {
        "presales": bool(cfg["presales_enabled"]),
        "on_failure": bool(cfg["on_failure_enabled"]),
        "note": note(cfg, lang) if used else "",
        "items": [
            {**item, "name": item["label"] or pick(KIND_NAME[item["kind"]], lang)}
            for item in cfg["items"]
        ]
        if used
        else [],
    }


def failure_text(ts: dict[str, Any] | None, lang: str) -> str | None:
    """The system message posted into the thread when an order's placement fails, or None when
    the owner has not enabled it (or has no channels configured)."""
    cfg = config(ts)
    if not cfg["on_failure_enabled"] or not cfg["items"]:
        return None
    lines = [note(cfg, lang)]
    for item in cfg["items"]:
        name = item["label"] or pick(KIND_NAME[item["kind"]], lang)
        handle = item["value"] or item["url"]
        detail = f"{item['value']} ({item['url']})" if item["value"] and item["url"] else handle
        lines.append(f"· {name}: {detail}")
    return "\n".join(lines)[:MAX_TEXT]
