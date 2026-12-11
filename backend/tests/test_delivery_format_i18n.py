"""ADR-061 (issue #131 §4): delivery labels ("You will receive:") per language.

``delivery_format_i18n`` holds the labels per locale; ``delivery_format`` stays the fallback. Every
language must name the same number of parts, because the labels are laid over the delivered card's
parts in order."""

from __future__ import annotations

import uuid

from app.models import Product
from tests.helpers import buy
from tests.test_content import PROD

API = "/api/v1/admin/products"
EN = "Account----Password----2FA----Notes"
ZH = "账号----密码----2FA密钥----备注"


async def _product(admin, **over) -> dict:
    r = await admin.post(API, json={**PROD, **over})
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_buyer_sees_the_labels_of_their_language(env):
    admin, _ = await env.login("admin")
    p = await _product(admin, delivery_format=EN, delivery_format_i18n={"en": EN, "zh-CN": ZH})
    assert p["delivery_format_i18n"] == {"en": EN, "zh-CN": ZH}
    pub = env.client()
    url = f"/api/v1/products/{p['id']}"
    assert (await pub.get(url, params={"lang": "en"})).json()["delivery_format"] == EN
    assert (await pub.get(url, params={"lang": "zh-CN"})).json()["delivery_format"] == ZH
    zh_header = {"Accept-Language": "zh-CN,zh;q=0.9"}
    assert (await pub.get(url, headers=zh_header)).json()["delivery_format"] == ZH
    # the delivered order labels the card's parts in the buyer's language as well
    async with env.api_session() as db:
        prod = await db.get(Product, uuid.UUID(p["id"]))
    await env.import_codes(prod, ["g@x.com----pw----2fa----note", "h@x.com----pw----2fa----note"])
    buyer, _ = await env.login("buyer")
    order = await buy(buyer, prod)
    assert order["delivery_info"]["format_labels"] == ["Account", "Password", "2FA", "Notes"]
    r = await buyer.get(f"/api/v1/orders/{order['id']}", params={"lang": "zh-CN"})
    assert r.json()["delivery_info"]["format_labels"] == ["账号", "密码", "2FA密钥", "备注"]


async def test_a_product_with_only_delivery_format_shows_it_in_every_language(env):
    admin, _ = await env.login("admin")
    p = await _product(admin, delivery_format=ZH)  # what every product had before ADR-061
    assert p["delivery_format_i18n"] == {"en": "", "zh-CN": ""}
    pub = env.client()
    for lang in ("en", "zh-CN"):
        d = (await pub.get(f"/api/v1/products/{p['id']}", params={"lang": lang})).json()
        assert d["delivery_format"] == ZH
    # only one locale set and no fallback text: that locale is used for the other one too
    p2 = await _product(admin, delivery_format=None, delivery_format_i18n={"zh-CN": ZH})
    d = (await pub.get(f"/api/v1/products/{p2['id']}", params={"lang": "en"})).json()
    assert d["delivery_format"] == ZH


async def test_every_language_needs_the_same_number_of_labels(env):
    admin, _ = await env.login("admin")
    r = await admin.post(
        API, json={**PROD, "delivery_format": EN, "delivery_format_i18n": {"zh-CN": "账号----密码"}}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "delivery_format_mismatch"
    p = await _product(admin, delivery_format=EN, delivery_format_i18n={"en": EN, "zh-CN": ZH})
    url = f"{API}/{p['id']}"
    # a patch of one language, of the fallback text, or of the separator is checked as a whole
    r = await admin.patch(url, json={"delivery_format_i18n": {"en": EN, "zh-CN": "账号----密码"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "delivery_format_mismatch"
    r = await admin.patch(url, json={"delivery_format": "Account----Password"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "delivery_format_mismatch"
    r = await admin.patch(url, json={"delivery_separator": "|"})  # "a----b" is ONE label with |
    assert r.status_code == 200  # every text is one label then: still the same count
    r = await admin.patch(
        url,
        json={
            "delivery_separator": "|",
            "delivery_format": "Account|Password",
            "delivery_format_i18n": {"en": "Account|Password", "zh-CN": "账号|密码"},
        },
    )
    assert r.status_code == 200, r.text
    d = (await env.client().get(f"/api/v1/products/{p['id']}", params={"lang": "zh-CN"})).json()
    assert d["delivery_format"] == "账号|密码" and d["delivery_separator"] == "|"
    # {} clears the map: the fallback text is shown again
    r = await admin.patch(url, json={"delivery_format_i18n": {}})
    assert r.status_code == 200 and r.json()["delivery_format_i18n"] == {"en": "", "zh-CN": ""}


async def test_only_known_languages_and_printable_labels_are_accepted(env):
    admin, _ = await env.login("admin")
    for bad in ({"fr": EN}, {"en": "a\nb"}, {"en": "x" * 501}):
        r = await admin.post(API, json={**PROD, "delivery_format_i18n": bad})
        assert r.status_code == 422, bad
    # blank entries are dropped rather than stored
    p = await _product(
        admin, delivery_format=EN, delivery_format_i18n={"en": "  ", "zh-CN": f" {ZH} "}
    )
    assert p["delivery_format_i18n"] == {"en": "", "zh-CN": ZH}


async def test_an_admin_cannot_change_another_tenants_labels(env):
    from sqlalchemy import text

    admin, _ = await env.login("admin")
    theirs = await env.product(tenant_id=env.other_tenant_id)
    r = await admin.patch(f"{API}/{theirs.id}", json={"delivery_format_i18n": {"en": "X"}})
    assert r.status_code == 404
    async with env.owner_session(env.other_tenant_id) as db:
        got = await db.scalar(
            text("SELECT delivery_format_i18n FROM products WHERE id = :i"), {"i": theirs.id}
        )
    assert got in ({}, "{}")


def _migration():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "migrations/versions/0045_delivery_format_i18n.py"
    spec = importlib.util.spec_from_file_location("m0045", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_the_migration_gives_the_api_defaults_their_chinese_labels(env):
    from sqlalchemy import text

    m = _migration()
    for en, zh in m.DEFAULTS:
        assert len(en.split("----")) == len(zh.split("----")), en
    admin, _ = await env.login("admin")
    default = await _product(admin, delivery_format="Card code")
    typed = await _product(admin, delivery_format=ZH)  # staff text: never touched
    async with env.owner_session() as db:
        for en, zh in m.DEFAULTS:
            await db.execute(text(m.BACKFILL), {"en": en, "zh": zh})
        await db.commit()
    pub = env.client()
    url = f"/api/v1/products/{default['id']}"
    assert (await pub.get(url, params={"lang": "zh-CN"})).json()["delivery_format"] == "卡密"
    assert (await pub.get(url, params={"lang": "en"})).json()["delivery_format"] == "Card code"
    r = await admin.get(f"{API}/{typed['id']}")
    assert r.json()["delivery_format_i18n"] == {"en": "", "zh-CN": ""}
