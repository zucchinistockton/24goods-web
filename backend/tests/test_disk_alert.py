"""Issue #129: platform staff hear about the shared host disk before it fills up."""

from __future__ import annotations

from app.core import notify_tg
from app.modules.payments import reconcile
from tests.test_epay_gateway_alerts import tg  # noqa: F401  (fixture)
from tests.test_telegram_v52 import _enable

GB = 1024**3


def probe(free_gb: float, total_gb: float = 22):
    def _probe(_path: str) -> tuple[int, int]:
        return int(free_gb * GB), int(total_gb * GB)

    return _probe


def broken(_path: str) -> tuple[int, int]:
    raise OSError("statvfs failed")


async def test_low_disk_alerts_once_per_window(env, tg):  # noqa: F811
    admin, _ = await env.login("admin")
    await _enable(env, admin)
    # production on 2026-12-10: 5.1 GB of 22 GB free (23 %) is fine
    assert reconcile.alert_disk_low(env.res, [env.tenant_id], probe(5.1)) is False
    await notify_tg.drain()
    assert tg.calls == []
    assert reconcile.alert_disk_low(env.res, [env.tenant_id], probe(2.9)) is True  # < 3 GB
    await notify_tg.drain()
    assert len(tg.calls) == 1, tg.texts
    assert "2.9 GB free of 22.0 GB (13 %)" in tg.texts[0]
    assert "URGENT" in tg.texts[0]
    assert reconcile.alert_disk_low(env.res, [env.tenant_id], probe(1.0)) is True
    await notify_tg.drain()
    assert len(tg.calls) == 1  # throttled: at most one alert per 6 h


async def test_percentage_threshold_no_platform_and_probe_errors(env, tg):  # noqa: F811
    admin, _ = await env.login("admin")
    await _enable(env, admin)
    # 14 GB free is plenty of bytes but under 15 % of a 100 GB disk
    assert reconcile.alert_disk_low(env.res, [], probe(14, 100)) is True
    await notify_tg.drain()
    assert tg.calls == []  # no platform tenant given: nobody is told (resellers never are)
    assert reconcile.alert_disk_low(env.res, [env.tenant_id], broken) is False  # never raises
    free, total = reconcile.disk_free("/")
    assert 0 <= free <= total and total > 0
