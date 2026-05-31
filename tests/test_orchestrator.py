import asyncio

import pytest

from app.core.config import Settings
from app.models.domain import (
    ClampStatus,
    FuelGrade,
    StaticClampReading,
    UndergroundTank,
    UnloadStage,
    ValveState,
)
from app.models.schemas import RfidFuelData
from app.services.alarm_service import AlarmService
from app.services.clamp_service import StaticClampService
from app.services.fuel_match_service import FuelMatchService
from app.services.orchestrator import UnloadOrchestrator
from app.services.valve_service import ValveControlService
from app.services.volume_service import VolumeSafetyService


@pytest.fixture
def setup() -> tuple:
    settings = Settings()
    settings.clamp_staleness_threshold_sec = 2.0
    settings.iot_poll_interval_ms = 200
    settings.volume_safety_margin_ratio = 0.05
    clamp_svc = StaticClampService(settings)
    fuel_svc = FuelMatchService()
    valve_svc = ValveControlService(settings)
    volume_svc = VolumeSafetyService(settings)
    alarm_svc = AlarmService(settings)

    fuel_svc.register_tank(
        UndergroundTank(
            tank_id="TANK-92",
            fuel_grade=FuelGrade.GRADE_92,
            capacity_litres=30000,
            current_litres=12000,
        )
    )
    fuel_svc.register_tank(
        UndergroundTank(
            tank_id="TANK-95",
            fuel_grade=FuelGrade.GRADE_95,
            capacity_litres=30000,
            current_litres=8000,
        )
    )

    orch = UnloadOrchestrator(clamp_svc, fuel_svc, valve_svc, volume_svc, alarm_svc)
    return orch, clamp_svc, fuel_svc, valve_svc, volume_svc, alarm_svc


@pytest.mark.asyncio
async def test_full_happy_path_with_sufficient_volume(setup: tuple) -> None:
    orch, *_ = setup
    session = await orch.start_unload(
        tanker_id="TRUCK-001",
        rfid_chip_id="RFID-001",
        target_tank_id="TANK-92",
        valve_id="VALVE-1",
        clamp_id="C1",
        fuel_volume_litres=10000,
    )
    assert session.stage == UnloadStage.CLAMP_CHECK
    assert session.tanker.fuel_volume_litres == 10000

    safe_reading = StaticClampReading(clamp_id="C1", resistance_ohm=5.0)
    session = await orch.process_clamp_reading(session.session_id, safe_reading, "VALVE-1")
    assert session.clamp_status == ClampStatus.ATTACHED_SAFE
    assert session.stage == UnloadStage.FUEL_MATCH

    rfid = RfidFuelData(rfid_chip_id="RFID-001", fuel_grade=FuelGrade.GRADE_92, tanker_id="TRUCK-001")
    session = await orch.process_rfid_data(session.session_id, rfid, "VALVE-1")
    assert session.fuel_match_passed
    assert session.volume_check_passed
    assert session.stage == UnloadStage.UNLOADING
    assert session.valve_state == ValveState.UNLOCKED
    assert session.available_space_litres is not None
    assert session.available_space_litres > 10000

    session = await orch.complete_unload(session.session_id, "VALVE-1")
    assert session.stage == UnloadStage.COMPLETED
    assert session.valve_state == ValveState.LOCKED


@pytest.mark.asyncio
async def test_unsafe_clamp_aborts(setup: tuple) -> None:
    orch, *_ = setup
    session = await orch.start_unload(
        tanker_id="TRUCK-002",
        rfid_chip_id="RFID-002",
        target_tank_id="TANK-92",
        valve_id="VALVE-2",
        clamp_id="C2",
        fuel_volume_litres=10000,
    )

    unsafe_reading = StaticClampReading(clamp_id="C2", resistance_ohm=100.0)
    session = await orch.process_clamp_reading(session.session_id, unsafe_reading, "VALVE-2")
    assert session.stage == UnloadStage.ABORTED
    assert session.clamp_status == ClampStatus.ATTACHED_UNSAFE
    assert session.valve_state == ValveState.LOCKED


@pytest.mark.asyncio
async def test_fuel_mismatch_emergency_lock(setup: tuple) -> None:
    orch, *_ = setup
    session = await orch.start_unload(
        tanker_id="TRUCK-003",
        rfid_chip_id="RFID-003",
        target_tank_id="TANK-95",
        valve_id="VALVE-3",
        clamp_id="C3",
        fuel_volume_litres=10000,
    )

    safe_reading = StaticClampReading(clamp_id="C3", resistance_ohm=5.0)
    session = await orch.process_clamp_reading(session.session_id, safe_reading, "VALVE-3")
    assert session.stage == UnloadStage.FUEL_MATCH

    mismatched_rfid = RfidFuelData(
        rfid_chip_id="RFID-003",
        fuel_grade=FuelGrade.GRADE_92,
        tanker_id="TRUCK-003",
    )
    session = await orch.process_rfid_data(session.session_id, mismatched_rfid, "VALVE-3")
    assert not session.fuel_match_passed
    assert session.stage == UnloadStage.ABORTED
    assert session.valve_state == ValveState.EMERGENCY_LOCKED
    assert "92号" in session.abort_reason
    assert "95号" in session.abort_reason


@pytest.mark.asyncio
async def test_clamp_failure_during_unloading(setup: tuple) -> None:
    orch, *_ = setup
    session = await orch.start_unload(
        tanker_id="TRUCK-004",
        rfid_chip_id="RFID-004",
        target_tank_id="TANK-92",
        valve_id="VALVE-4",
        clamp_id="C4",
        fuel_volume_litres=10000,
    )

    safe = StaticClampReading(clamp_id="C4", resistance_ohm=5.0)
    session = await orch.process_clamp_reading(session.session_id, safe, "VALVE-4")

    rfid = RfidFuelData(rfid_chip_id="RFID-004", fuel_grade=FuelGrade.GRADE_92, tanker_id="TRUCK-004")
    session = await orch.process_rfid_data(session.session_id, rfid, "VALVE-4")
    assert session.stage == UnloadStage.UNLOADING

    unsafe = StaticClampReading(clamp_id="C4", resistance_ohm=50.0)
    session = await orch.process_clamp_reading(session.session_id, unsafe, "VALVE-4")
    assert session.stage == UnloadStage.ABORTED
    assert session.valve_state == ValveState.EMERGENCY_LOCKED


@pytest.mark.asyncio
async def test_volume_insufficient_triggers_alarm(setup: tuple) -> None:
    orch, clamp_svc, *_ = setup
    session = await orch.start_unload(
        tanker_id="TRUCK-OVERFLOW",
        rfid_chip_id="RFID-OVER",
        target_tank_id="TANK-92",
        valve_id="VALVE-OVER",
        clamp_id="COV",
        fuel_volume_litres=25000,
    )

    safe = StaticClampReading(clamp_id="COV", resistance_ohm=5.0)
    session = await orch.process_clamp_reading(session.session_id, safe, "VALVE-OVER")
    assert session.stage == UnloadStage.FUEL_MATCH

    rfid = RfidFuelData(rfid_chip_id="RFID-OVER", fuel_grade=FuelGrade.GRADE_92, tanker_id="TRUCK-OVERFLOW")
    session = await orch.process_rfid_data(session.session_id, rfid, "VALVE-OVER")

    assert session.fuel_match_passed
    assert not session.volume_check_passed
    assert session.stage == UnloadStage.ABORTED
    assert session.valve_state == ValveState.LOCKED
    assert "容积不足" in session.abort_reason
    assert "溢出" in session.abort_reason
    assert any("警报器语音播报已触发" in log for log in session.audit_log)


@pytest.mark.asyncio
async def test_zero_volume_rejected(setup: tuple) -> None:
    orch, *_ = setup
    with pytest.raises(ValueError, match="油量必须大于0"):
        await orch.start_unload(
            tanker_id="TRUCK-ZERO",
            rfid_chip_id="RFID-ZERO",
            target_tank_id="TANK-92",
            valve_id="VALVE-ZERO",
            clamp_id="CZ",
            fuel_volume_litres=0,
        )


@pytest.mark.asyncio
async def test_watchdog_timeout_triggers_emergency_lock() -> None:
    settings = Settings()
    settings.clamp_staleness_threshold_sec = 1.0
    settings.iot_poll_interval_ms = 200
    settings.volume_safety_margin_ratio = 0.05
    clamp_svc = StaticClampService(settings)
    fuel_svc = FuelMatchService()
    valve_svc = ValveControlService(settings)
    volume_svc = VolumeSafetyService(settings)
    alarm_svc = AlarmService(settings)

    fuel_svc.register_tank(
        UndergroundTank(
            tank_id="TANK-92",
            fuel_grade=FuelGrade.GRADE_92,
            capacity_litres=30000,
            current_litres=12000,
        )
    )

    orch = UnloadOrchestrator(clamp_svc, fuel_svc, valve_svc, volume_svc, alarm_svc)

    await clamp_svc.start_watchdog()
    try:
        session = await orch.start_unload(
            tanker_id="TRUCK-WD",
            rfid_chip_id="RFID-WD",
            target_tank_id="TANK-92",
            valve_id="VALVE-WD",
            clamp_id="CWD",
            fuel_volume_litres=10000,
        )

        safe = StaticClampReading(clamp_id="CWD", resistance_ohm=5.0)
        session = await orch.process_clamp_reading(session.session_id, safe, "VALVE-WD")

        rfid = RfidFuelData(rfid_chip_id="RFID-WD", fuel_grade=FuelGrade.GRADE_92, tanker_id="TRUCK-WD")
        session = await orch.process_rfid_data(session.session_id, rfid, "VALVE-WD")
        assert session.stage == UnloadStage.UNLOADING
        assert session.valve_state == ValveState.UNLOCKED

        await asyncio.sleep(2.0)

        session = orch.get_session(session.session_id)
        assert session is not None
        assert session.stage == UnloadStage.ABORTED
        assert session.valve_state == ValveState.EMERGENCY_LOCKED
        assert session.clamp_status == ClampStatus.DETACHED
    finally:
        await clamp_svc.stop_watchdog()


@pytest.mark.asyncio
async def test_no_deadlock_under_concurrent_reads_writes(setup: tuple) -> None:
    orch, clamp_svc, *_ = setup
    session = await orch.start_unload(
        tanker_id="TRUCK-CONC",
        rfid_chip_id="RFID-CONC",
        target_tank_id="TANK-92",
        valve_id="VALVE-CONC",
        clamp_id="CC",
        fuel_volume_litres=10000,
    )

    safe = StaticClampReading(clamp_id="CC", resistance_ohm=5.0)
    session = await orch.process_clamp_reading(session.session_id, safe, "VALVE-CONC")

    async def writer() -> None:
        for i in range(50):
            r = StaticClampReading(clamp_id="CC", resistance_ohm=5.0 + (i % 3) * 0.1)
            await clamp_svc.ingest_reading(r)

    async def reader() -> None:
        for _ in range(50):
            await clamp_svc.is_safe("CC")
            await clamp_svc.get_status("CC")
            await clamp_svc.get_resistance("CC")

    await asyncio.gather(writer(), reader())

    status = await clamp_svc.get_status("CC")
    assert status == ClampStatus.ATTACHED_SAFE


@pytest.mark.asyncio
async def test_volume_check_with_exact_capacity(setup: tuple) -> None:
    orch, *_ = setup
    tank = UndergroundTank(
        tank_id="TANK-EXACT",
        fuel_grade=FuelGrade.GRADE_92,
        capacity_litres=30000,
        current_litres=12000,
    )
    from app.services.fuel_match_service import FuelMatchService

    fuel_svc = FuelMatchService()
    fuel_svc.register_tank(tank)

    settings = Settings()
    settings.volume_safety_margin_ratio = 0.05
    from app.services.clamp_service import StaticClampService
    from app.services.valve_service import ValveControlService
    from app.services.volume_service import VolumeSafetyService
    from app.services.alarm_service import AlarmService

    clamp_svc = StaticClampService(settings)
    valve_svc = ValveControlService(settings)
    volume_svc = VolumeSafetyService(settings)
    alarm_svc = AlarmService(settings)
    orch2 = UnloadOrchestrator(clamp_svc, fuel_svc, valve_svc, volume_svc, alarm_svc)

    available = tank.available_space_litres(0.05)

    session = await orch2.start_unload(
        tanker_id="TRUCK-EXACT",
        rfid_chip_id="RFID-EXACT",
        target_tank_id="TANK-EXACT",
        valve_id="VALVE-EXACT",
        clamp_id="CEX",
        fuel_volume_litres=available,
    )

    safe = StaticClampReading(clamp_id="CEX", resistance_ohm=5.0)
    session = await orch2.process_clamp_reading(session.session_id, safe, "VALVE-EXACT")

    rfid = RfidFuelData(rfid_chip_id="RFID-EXACT", fuel_grade=FuelGrade.GRADE_92, tanker_id="TRUCK-EXACT")
    session = await orch2.process_rfid_data(session.session_id, rfid, "VALVE-EXACT")

    assert session.volume_check_passed
    assert session.stage == UnloadStage.UNLOADING
