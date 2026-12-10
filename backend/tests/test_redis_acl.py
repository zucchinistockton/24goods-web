"""The procurement process talks to Redis as the ACL user ``procurement`` (deploy/bootstrap.sh).

Every other test uses the default (all-powerful) Redis user, so a command missing from that ACL
only failed in production: the SMS route cooling (MGET / SET / DEL) never worked from #127 until
issue #130. These tests build a user from the exact ``bootstrap.sh`` rule line and run the real
procurement Redis helpers through it, and check that the user still cannot touch other keys.
"""

from __future__ import annotations

import logging
import re
import secrets
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest

BOOTSTRAP = Path(__file__).resolve().parents[2] / "deploy" / "bootstrap.sh"
_LINE = re.compile(r'^user (?P<name>\S+) on #\$\(sha "\$\w+"\) (?P<rules>.+)$')


def acl_rules(user: str) -> list[str]:
    """The rules of ``user`` as bootstrap.sh writes them, without the password token."""
    for line in BOOTSTRAP.read_text().splitlines():
        m = _LINE.match(line.strip())
        if m and m["name"] == user:
            return m["rules"].split()
    raise AssertionError(f"no ACL line for {user!r} in {BOOTSTRAP}")


@pytest.fixture
async def proc_redis(services: Any) -> AsyncIterator[Any]:
    from redis.asyncio import Redis

    name, pw = f"acltest-{secrets.token_hex(4)}", secrets.token_hex(16)
    # +select only because the tests use DB 15; production connects to DB 0 (no SELECT sent)
    rules = [*acl_rules("procurement"), "+select"]
    await services.redis.execute_command("ACL", "SETUSER", name, "reset", "on", f">{pw}", *rules)
    u = urlsplit(services.redis_url)
    netloc = f"{name}:{pw}@{u.hostname}:{u.port or 6379}"
    client = Redis.from_url(urlunsplit((u.scheme, netloc, u.path, "", "")), socket_timeout=5)
    try:
        yield client
    finally:
        await client.aclose()
        await services.redis.execute_command("ACL", "DELUSER", name)


def test_bootstrap_grants_what_procurement_uses() -> None:
    rules = acl_rules("procurement")
    assert "~rl:proc:*" in rules and "-@all" in rules  # scoped, deny by default
    for cmd in ("+get", "+mget", "+set", "+del", "+incr", "+expire", "+multi", "+exec"):
        assert cmd in rules, cmd


async def test_sms_cooling_and_streak_work_under_the_acl(
    services: Any, proc_redis: Any, caplog: pytest.LogCaptureFixture
) -> None:
    from app.procurement import sms

    ctx = SimpleNamespace(redis=proc_redis)
    pid = uuid.uuid4()
    params = {"cool_no_code_streak": 2, "cool_no_code_min": 5}
    caplog.set_level(logging.WARNING, logger="app.procurement.sms")

    assert await sms._cooled(ctx, pid, [182, 52]) == set()  # MGET
    assert not await sms._streak(ctx, pid, 182, params, code=False)  # INCR + EXPIRE
    assert await sms._streak(ctx, pid, 182, params, code=False)  # DEL + SET ... EX
    assert await sms._cooled(ctx, pid, [182, 52]) == {182}
    assert 0 < int(await services.redis.ttl(sms.COOL.format(product=pid, country=182))) <= 300
    assert await services.redis.get(sms.STREAK.format(product=pid, country=182)) is None

    # a code resets the streak of that route
    assert not await sms._streak(ctx, pid, 52, params, code=False)
    assert not await sms._streak(ctx, pid, 52, params, code=True)
    assert await services.redis.get(sms.STREAK.format(product=pid, country=52)) is None
    assert not [r for r in caplog.records if r.name == "app.procurement.sms"]


async def test_rate_limits_cache_and_progress_work_under_the_acl(proc_redis: Any) -> None:
    from app.core.ratelimit import hit
    from app.procurement.notify import notify_progress_changed

    ident = secrets.token_hex(4)
    assert (await hit(proc_redis, "proc:acltest", ident, 2, 60))[0]
    assert (await hit(proc_redis, "proc:acltest", ident, 2, 60))[0]
    assert not (await hit(proc_redis, "proc:acltest", ident, 2, 60))[0]
    # the half-check dedup cache (procurement/halfcheck.py) writes with SET ... EX
    key = f"rl:proc:halfcheck-tok:{ident}"
    await proc_redis.set(key, "{}", ex=60)
    assert await proc_redis.get(key) == b"{}"
    assert await notify_progress_changed(proc_redis, uuid.uuid4(), uuid.uuid4())


async def test_acl_still_scoped_to_procurement_keys(proc_redis: Any) -> None:
    from redis.exceptions import NoPermissionError

    with pytest.raises(NoPermissionError):
        await proc_redis.set("sess:acltest", "1")  # another process's keys
    with pytest.raises(NoPermissionError):
        await proc_redis.delete("rl:auth:acltest")
    with pytest.raises(NoPermissionError):
        await proc_redis.keys("*")  # not granted at all
    with pytest.raises(NoPermissionError):
        await proc_redis.publish("rt:other", "x")  # only rt:procprogress
