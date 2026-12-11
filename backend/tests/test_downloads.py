"""Admin file library (owner 2026-12-11): a stable slug, versions, and hostile uploads.

The owner's reason for the indirection: *"the plugin may be updated … we wouldn't have to modify
the product URL every time"*. So the tests that matter are: the URL survives a new version, the
bytes behind it change, and nothing but an allow-listed type gets stored behind a trusted link.
"""

from __future__ import annotations

import hashlib
import io
import zipfile

from sqlalchemy import text

API = "/api/v1"


def a_zip(name: str = "manifest.json", body: bytes = b'{"version":"1"}') -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, body)
    return buf.getvalue()


A_PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


async def make_file(admin, **over) -> dict:
    body = {
        "slug": "google-cookie-extension",
        "title_i18n": {"en": "Google cookie helper", "zh-CN": "Google Cookie 插件"},
        "note_i18n": {"en": "Chrome: open chrome://extensions and load it unpacked."},
        "visibility": "buyer",
        "status": "active",
        **over,
    }
    r = await admin.post(f"{API}/admin/downloads", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def upload(admin, file_id: str, version: str, data: bytes, name: str = "plugin.zip", **form):
    return await admin.post(
        f"{API}/admin/downloads/{file_id}/versions",
        files={"file": (name, data, "application/octet-stream")},
        data={"version": version, **form},
    )


async def test_the_link_stays_the_same_when_the_plugin_is_updated(env):
    admin, _ = await env.login("admin")
    buyer, _ = await env.login("buyer")
    f = await make_file(admin)
    assert f["url"] == f"{API}/downloads/google-cookie-extension/file"
    assert f["versions"] == []
    # no version yet: the link is a 404, not an empty download
    assert (await buyer.get(f"{API}/downloads/google-cookie-extension")).status_code == 404

    v1 = a_zip(body=b'{"version":"1.4.0"}')
    r = await upload(admin, f["id"], "1.4.0", v1)
    assert r.status_code == 200, r.text
    assert [v["version"] for v in r.json()["versions"]] == ["1.4.0"]
    assert r.json()["versions"][0]["current"] is True
    assert r.json()["versions"][0]["sha256"] == hashlib.sha256(v1).hexdigest()
    assert r.json()["versions"][0]["mime"] == "application/zip"

    info = (await buyer.get(f"{API}/downloads/google-cookie-extension")).json()
    assert info["version"] == "1.4.0" and info["filename"] == "plugin.zip"
    assert info["bytes"] == len(v1) and info["title"] == "Google cookie helper"
    got = await buyer.get(f"{API}/downloads/google-cookie-extension/file")
    assert got.status_code == 200 and got.content == v1
    assert got.headers["content-type"].startswith("application/zip")
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-disposition"].startswith("attachment;")
    assert got.headers["x-download-version"] == "1.4.0"

    # the whole point: a new version behind the SAME url
    v2 = a_zip(body=b'{"version":"1.5.0"}')
    r = await upload(admin, f["id"], "1.5.0", v2)
    assert r.status_code == 200, r.text
    assert {v["version"]: v["current"] for v in r.json()["versions"]} == {
        "1.5.0": True,
        "1.4.0": False,
    }
    got = await buyer.get(f"{API}/downloads/google-cookie-extension/file")
    assert got.content == v2 and got.headers["x-download-version"] == "1.5.0"

    # ...and a roll-back is promoting the old row, still the same url
    old = next(v for v in r.json()["versions"] if v["version"] == "1.4.0")
    r = await admin.post(f"{API}/admin/downloads/{f['id']}/versions/{old['id']}/current")
    assert r.status_code == 200, r.text
    got = await buyer.get(f"{API}/downloads/google-cookie-extension/file")
    assert got.content == v1


async def test_only_allow_listed_types_get_behind_a_trusted_link(env):
    admin, _ = await env.login("admin")
    f = await make_file(admin, slug="guide")
    # a PDF and UTF-8 text are fine; the extension follows the sniffed type, not the name
    r = await upload(admin, f["id"], "pdf", A_PDF, name="guide.zip")
    assert r.status_code == 200, r.text
    assert r.json()["versions"][0]["filename"] == "guide.pdf"
    assert r.json()["versions"][0]["mime"] == "application/pdf"
    r = await upload(admin, f["id"], "txt", "hello 世界".encode(), name="../../etc/passwd")
    assert r.status_code == 200, r.text
    assert r.json()["versions"][0]["filename"].endswith(".txt")
    assert "/" not in r.json()["versions"][0]["filename"]
    # an ELF, a GIF renamed .zip and a NUL-bearing blob are refused
    for data, name in (
        (b"\x7fELF\x02\x01\x01\x00payload", "plugin.zip"),
        (b"GIF89a\x00\x01", "plugin.zip"),
        (b"MZ\x90\x00\x00\x00", "setup.zip"),
        (b"", "empty.zip"),
    ):
        r = await upload(admin, f["id"], f"bad-{len(data)}", data, name=name)
        assert r.status_code == 422, (name, r.status_code)
    assert [
        v["version"]
        for v in (await admin.get(f"{API}/admin/downloads")).json()["items"][0]["versions"]
    ] == ["txt", "pdf"]


async def test_an_oversize_upload_is_refused_without_buffering_it(env, monkeypatch):
    from app.modules.downloads import service as dl
    from app.modules.uploads import processing

    monkeypatch.setattr(dl, "MAX_DOWNLOAD_BYTES", 256)
    monkeypatch.setattr(processing, "MAX_DOWNLOAD_BYTES", 256)
    admin, _ = await env.login("admin")
    f = await make_file(admin, slug="big")
    r = await upload(admin, f["id"], "1", a_zip(body=b"x" * 512))
    assert r.status_code == 422
    assert (await admin.get(f"{API}/admin/downloads")).json()["items"][0]["versions"] == []


async def test_a_mixed_case_slug_is_stored_lowercase(env):
    admin, _ = await env.login("admin")
    f = await make_file(admin, slug="Plugin-ZIP")
    assert f["slug"] == "plugin-zip" and f["url"].endswith("/downloads/plugin-zip/file")


async def test_who_may_read_and_who_may_write(env):
    admin, _ = await env.login("admin")
    agent, _ = await env.login("agent")
    buyer, _ = await env.login("buyer")
    anon = env.client("testserver")

    f = await make_file(admin, slug="buyers-only", visibility="buyer")
    await upload(admin, f["id"], "1", a_zip())
    pub = await make_file(admin, slug="open-guide", visibility="public")
    await upload(admin, pub["id"], "1", A_PDF)

    # visibility=buyer: a signed-in buyer yes, an anonymous visitor is asked to sign in
    assert (await buyer.get(f"{API}/downloads/buyers-only/file")).status_code == 200
    assert (await anon.get(f"{API}/downloads/buyers-only/file")).status_code == 401
    assert (await anon.get(f"{API}/downloads/open-guide/file")).status_code == 200

    # disabled is a 404 for everyone, including the admin's own link
    r = await admin.patch(f"{API}/admin/downloads/{f['id']}", json={"status": "disabled"})
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert (await buyer.get(f"{API}/downloads/buyers-only/file")).status_code == 404
    assert (await admin.get(f"{API}/downloads/buyers-only")).status_code == 404

    # writing is admin-only; an agent cannot even list the library
    assert (await agent.get(f"{API}/admin/downloads")).status_code == 403
    assert (await agent.post(f"{API}/admin/downloads", json={"slug": "x1"})).status_code == 403
    assert (await buyer.get(f"{API}/admin/downloads")).status_code == 403
    # the bytes are not reachable through the generic file route: only through the slug
    att_id = await env.scalar("SELECT id FROM attachments WHERE purpose='download' LIMIT 1")
    assert att_id is not None
    assert (await buyer.get(f"{API}/files/{att_id}")).status_code == 404
    assert (await anon.get(f"{API}/files/{att_id}")).status_code == 401


async def test_slugs_versions_and_deletes_are_validated(env):
    admin, _ = await env.login("admin")
    for slug in ("", "a", "with space", "with_underscore", "-leading", "x" * 49, "a/b"):
        r = await admin.post(f"{API}/admin/downloads", json={"slug": slug})
        assert r.status_code == 422, slug
    f = await make_file(admin, slug="plugin")
    assert (await admin.post(f"{API}/admin/downloads", json={"slug": "plugin"})).status_code == 409
    await upload(admin, f["id"], "1.0", a_zip())
    assert (await upload(admin, f["id"], "1.0", a_zip())).status_code == 409  # same version twice
    for bad in ("", " ", "a" * 33, "1.0 beta", "../1.0"):
        assert (await upload(admin, f["id"], bad, a_zip())).status_code == 422, bad

    # the current version cannot be deleted out from under a published link
    items = (await admin.get(f"{API}/admin/downloads")).json()["items"]
    cur = next(v for v in items[0]["versions"] if v["current"])
    r = await admin.delete(f"{API}/admin/downloads/{f['id']}/versions/{cur['id']}")
    assert r.status_code == 422 and r.json()["error"]["code"] == "current"
    # a non-current one can, and the file row survives
    await upload(admin, f["id"], "2.0", a_zip(body=b"two"))
    r = await admin.delete(f"{API}/admin/downloads/{f['id']}/versions/{cur['id']}")
    assert r.status_code == 200 and [v["version"] for v in r.json()["versions"]] == ["2.0"]
    # deleting the whole entry takes the versions and the bytes with it
    assert (await admin.delete(f"{API}/admin/downloads/{f['id']}")).status_code == 204
    assert await env.scalar("SELECT count(*) FROM download_versions") == 0
    # the bytes go; the attachment row is tombstoned, because app_api may not DELETE one
    assert (
        await env.scalar(
            "SELECT count(*) FROM attachments WHERE purpose='download' AND deleted_at IS NULL"
        )
        == 0
    )


async def test_another_shop_s_library_is_invisible_and_its_slug_is_free(env):
    """Invariant 4: the slug namespace is per tenant and an id is not a cross-tenant handle."""
    admin, _ = await env.login("admin")
    async with env.owner_session(env.other_tenant_id) as db:
        far_id = await db.scalar(
            text(
                "INSERT INTO download_files (tenant_id, slug, visibility, status) "
                "VALUES (:t, 'shared-name', 'public', 'active') RETURNING id"
            ),
            {"t": env.other_tenant_id},
        )
    assert far_id is not None
    assert (await admin.get(f"{API}/admin/downloads")).json()["items"] == []
    assert (await admin.patch(f"{API}/admin/downloads/{far_id}", json={})).status_code == 404
    assert (await admin.delete(f"{API}/admin/downloads/{far_id}")).status_code == 404
    r = await upload(admin, str(far_id), "1", a_zip())
    assert r.status_code == 404
    # the other shop's slug does not block ours, and its (version-less) link stays a 404 here
    buyer, _ = await env.login("buyer")
    assert (await buyer.get(f"{API}/downloads/shared-name")).status_code == 404
    mine = await make_file(admin, slug="shared-name")
    assert mine["slug"] == "shared-name"
