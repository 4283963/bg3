import asyncio
import time

import pytest

from app.core.config import Settings
from app.models.domain import ClampStatus, StaticClampReading


@pytest.fixture
def svc() -> "StaticClampService":
    from app.services.clamp_service import StaticClampService

    s = Settings()
    s.clamp_staleness_threshold_sec = 2.0
    s.iot_poll_interval_ms = 200
    return StaticClampService(s)


@pytest.mark.asyncio
async def test_safe_resistance(svc: "StaticClampService") -> None:
    reading = StaticClampReading(clamp_id="C1", resistance_ohm=5.0)
    status = await svc.ingest_reading(reading)
    assert status == ClampStatus.ATTACHED_SAFE
    assert await svc.is_safe("C1")


@pytest.mark.asyncio
async def test_unsafe_high_resistance(svc: "StaticClampService") -> None:
    reading = StaticClampReading(clamp_id="C1", resistance_ohm=100.0)
    status = await svc.ingest_reading(reading)
    assert status == ClampStatus.ATTACHED_UNSAFE
    assert not await svc.is_safe("C1")


@pytest.mark.asyncio
async def test_unsafe_zero_resistance(svc: "StaticClampService") -> None:
    reading = StaticClampReading(clamp_id="C1", resistance_ohm=0.0)
    status = await svc.ingest_reading(reading)
    assert status == ClampStatus.ATTACHED_UNSAFE
    assert not await svc.is_safe("C1")


@pytest.mark.asyncio
async def test_boundary_resistance(svc: "StaticClampService") -> None:
    r_min = StaticClampReading(clamp_id="C1", resistance_ohm=1.0)
    assert await svc.ingest_reading(r_min) == ClampStatus.ATTACHED_SAFE

    r_max = StaticClampReading(clamp_id="C1", resistance_ohm=10.0)
    assert await svc.ingest_reading(r_max) == ClampStatus.ATTACHED_SAFE


@pytest.mark.asyncio
async def test_unknown_clamp_not_safe(svc: "StaticClampService") -> None:
    assert not await svc.is_safe("NONEXISTENT")


@pytest.mark.asyncio
async def test_staleness_triggers_detached(svc: "StaticClampService") -> None:
    reading = StaticClampReading(clamp_id="C1", resistance_ohm=5.0)
    await svc.ingest_reading(reading)
    assert await svc.is_safe("C1")

    await asyncio.sleep(2.5)

    status = await svc.get_status("C1")
    assert status == ClampStatus.DETACHED
    assert not await svc.is_safe("C1")


@pytest.mark.asyncio
async def test_fresh_data_prevents_detached(svc: "StaticClampService") -> None:
    reading = StaticClampReading(clamp_id="C1", resistance_ohm=5.0)
    await svc.ingest_reading(reading)

    await asyncio.sleep(1.0)
    await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=6.0))

    status = await svc.get_status("C1")
    assert status == ClampStatus.ATTACHED_SAFE


@pytest.mark.asyncio
async def test_callback_on_status_change(svc: "StaticClampService") -> None:
    alerts = []

    async def on_alert(cid: str, status: ClampStatus, resistance: float) -> None:
        alerts.append((cid, status, resistance))

    svc.register_callback(on_alert)

    await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=5.0))
    assert len(alerts) == 0

    await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=100.0))
    assert len(alerts) == 1
    assert alerts[0] == ("C1", ClampStatus.ATTACHED_UNSAFE, 100.0)


@pytest.mark.asyncio
async def test_watchdog_detects_staleness() -> None:
    from app.services.clamp_service import StaticClampService

    s = Settings()
    s.clamp_staleness_threshold_sec = 1.0
    s.iot_poll_interval_ms = 200
    svc = StaticClampService(s)

    alerts = []

    async def on_alert(cid: str, status: ClampStatus, resistance: float) -> None:
        alerts.append((cid, status))

    svc.register_callback(on_alert)

    await svc.start_watchdog()
    try:
        await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=5.0))

        await asyncio.sleep(1.5)

        assert len(alerts) >= 1
        assert alerts[0] == ("C1", ClampStatus.DETACHED)
    finally:
        await svc.stop_watchdog()


@pytest.mark.asyncio
async def test_history_tracking(svc: "StaticClampService") -> None:
    await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=5.0))
    await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=100.0))
    await svc.ingest_reading(StaticClampReading(clamp_id="C1", resistance_ohm=3.0))

    history = await svc.get_history("C1")
    assert len(history) == 3
    assert history[0] == (5.0, ClampStatus.ATTACHED_SAFE)
    assert history[1] == (100.0, ClampStatus.ATTACHED_UNSAFE)
    assert history[2] == (3.0, ClampStatus.ATTACHED_SAFE)
