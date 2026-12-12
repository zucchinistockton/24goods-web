from __future__ import annotations

from tests.conftest import PASSWORD
from tests.helpers import solve_pow


async def register(c, **over):
    """POST /auth/register with a freshly solved proof of work."""
    body = {**REG, **over}
    body["pow"] = await solve_pow(c, "register")
    return await c.post("/api/v1/auth/register", json=body)


REG = {
    "email": "Alice@Example.com",
    "password": "s3cret-password",
    "display_name": "Alice",
    "locale": "zh-CN",
}


async def test_register_login_logout_and_cookie_flags(env):
    c = env.client()
    r = await register(c)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "id": r.json()["id"],
        "email": "alice@example.com",
        "display_name": "Alice",
        "role": "buyer",
        "locale": "zh-CN",
        "is_instant": False,
        "handle": None,
        "avatar_url": None,
        "avatar_preset": None,
    }
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("sid=") and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Max-Age=604800" in cookie  # buyer: 7 days
    assert (await c.get("/api/v1/auth/me")).status_code == 200
    pw_hash = await env.scalar("SELECT pw_hash FROM users WHERE email='alice@example.com'")
    assert pw_hash.startswith("$argon2id$")
    assert (await c.post("/api/v1/auth/logout")).status_code == 204
    r = await c.get("/api/v1/auth/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"


async def test_duplicate_and_validation(env):
    c = env.client()
    assert (await register(c)).status_code == 200
    r = await register(env.client(), email="alice@EXAMPLE.com")
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
    r = await register(env.client(), email="b@x.io", password="short")
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation"
    r = await register(env.client(), email="not-an-email")
    assert r.status_code == 422


async def test_login_generic_errors_and_session_rotation(env):
    user = await env.user("buyer", email="bob@example.com")
    c = env.client()
    bad = await c.post("/api/v1/auth/login", json={"email": "bob@example.com", "password": "nope"})
    unknown = await env.client().post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "nope"}
    )
    assert bad.status_code == unknown.status_code == 401
    assert bad.json() == unknown.json()  # no user enumeration
    r = await c.post("/api/v1/auth/login", json={"email": "BOB@example.com", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["id"] == str(user.id)
    first = c.cookies["sid"]
    r = await c.post("/api/v1/auth/login", json={"email": "bob@example.com", "password": PASSWORD})
    second = c.cookies["sid"]
    assert first != second
    stale = env.client()
    stale.cookies.set("sid", first)
    assert (await stale.get("/api/v1/auth/me")).status_code == 401  # old session destroyed


async def test_staff_session_ttl(env):
    await env.user("agent", email="agent@example.com")
    r = await env.client().post(
        "/api/v1/auth/login", json={"email": "agent@example.com", "password": PASSWORD}
    )
    assert "Max-Age=43200" in r.headers["set-cookie"]


async def test_login_rate_limit_per_ip(env):
    c = env.client()
    codes = [
        (
            await c.post("/api/v1/auth/login", json={"email": f"x{i}@e.com", "password": "x"})
        ).status_code
        for i in range(6)
    ]
    assert codes == [401] * 5 + [429]
    r = await c.post("/api/v1/auth/login", json={"email": "x@e.com", "password": "x"})
    assert r.json()["error"]["code"] == "rate_limited" and "retry-after" in r.headers


async def _login(env, body: dict, ip: str | None = None):
    """Login; after 3 failures the API demands a proof of work (428): solve it and retry."""
    c = env.client()
    headers = {"X-Forwarded-For": ip} if ip else {}
    r = await c.post("/api/v1/auth/login", json=body, headers=headers)
    if r.status_code == 428:
        assert r.json()["error"]["code"] == "pow_required"
        pow_ = await solve_pow(c, "login")
        r = await c.post("/api/v1/auth/login", json={**body, "pow": pow_}, headers=headers)
    return r


async def _fail(env, email: str, ip: str) -> int:
    r = await _login(env, {"email": email, "password": "wrong"}, ip)
    return r.status_code


async def _clear_ip_windows(env) -> None:
    async for key in env.s.redis.scan_iter("rl:loginfail:ip:*"):
        await env.s.redis.delete(key)


async def test_login_failures_per_email_and_ip(env):
    await env.user("buyer", email="target@example.com")
    codes = []
    for _ in range(11):
        await _clear_ip_windows(env)  # isolate the (email, ip) 10/h budget from 5/min/IP
        codes.append(await _fail(env, "target@example.com", "203.0.113.7"))
    assert codes == [401] * 10 + [429]
    # same email from another IP is not locked out by that pair budget
    assert await _fail(env, "target@example.com", "203.0.113.8") == 401


async def test_login_failures_per_email_cap_across_ips(env):
    await env.user("buyer", email="victim@example.com")
    codes = [await _fail(env, "victim@example.com", f"198.51.100.{i}") for i in range(51)]
    assert codes[:50] == [401] * 50 and codes[50] == 429


async def test_successful_logins_do_not_consume_budget(env):
    await env.user("buyer", email="happy@example.com")
    body = {"email": "happy@example.com", "password": PASSWORD}
    for _ in range(4):
        assert await _fail(env, "happy@example.com", "127.0.0.1") == 401
    codes = [(await _login(env, body)).status_code for _ in range(12)]
    assert codes == [200] * 12  # 12 > every limit: only failures are counted


async def test_register_rate_limit(env, monkeypatch):
    """The sixth registration from one IP inside a window is refused.

    The limiter is a FIXED window (``rl:<name>:<ident>:<now // window_s>``), so six registrations
    that straddle a minute boundary land in two windows and the sixth is only the fourth of its
    own — it is allowed, and the test fails having found nothing wrong. Each registration here
    solves a proof of work and writes a user, so on a loaded CI runner the six take long enough
    for that to happen: it failed exactly this way on main (run 48952430490, 2026-12-12), which is
    the worst kind of failure on a security guard because the next person re-runs it instead of
    reading it.
    Pinning the clock *inside the limiter module only* puts all six in one window. The stdlib
    ``time`` stays untouched everywhere else (sessions, audit rows, Redis expiry), and the limiter
    is still the real one over real Redis — only the window boundary stops moving. Redis is
    flushed per test, so the pinned window always starts empty.
    """
    from types import SimpleNamespace

    from app.core import ratelimit

    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(time=lambda: 1_700_000_000.0))

    c = env.client()
    codes = []
    for i in range(6):
        r = await register(c, email=f"u{i}@example.com")
        codes.append(r.status_code)
    assert codes == [200] * 5 + [429]


async def test_untrusted_forwarded_for_is_ignored():
    from ipaddress import ip_network

    from app.core.middleware import client_ip_from

    trusted = (ip_network("10.0.0.0/8"),)
    assert client_ip_from("198.51.100.7", "1.2.3.4", trusted) == "198.51.100.7"
    assert client_ip_from("10.0.0.2", "1.2.3.4, 10.0.0.9", trusted) == "1.2.3.4"
    assert client_ip_from("10.0.0.2", "6.6.6.6, 1.2.3.4", trusted) == "1.2.3.4"
    assert client_ip_from("10.0.0.2", "garbage", trusted) == "10.0.0.2"


async def test_csrf_header_required_for_unsafe_methods(env):
    raw = env.client(csrf=False)
    r = await raw.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 403 and r.json() == {
        "error": {"code": "csrf", "message": "Missing or invalid CSRF header"}
    }
    r = await raw.post("/api/v1/auth/logout", headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 403
    assert (await raw.get("/api/v1/categories")).status_code == 200  # safe method


async def test_security_headers_and_request_id(env):
    r = await env.client().get("/api/v1/categories", headers={"X-Request-ID": "abcdef123456"})
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-request-id"] == "abcdef123456"
    r = await env.client().get("/api/v1/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
