from app.core.config import Settings
from app.models.domain import FuelGrade, UndergroundTank
from app.services.volume_service import VolumeSafetyService


def test_volume_sufficient() -> None:
    s = Settings()
    s.volume_safety_margin_ratio = 0.05
    svc = VolumeSafetyService(s)

    tank = UndergroundTank(
        tank_id="T1",
        fuel_grade=FuelGrade.GRADE_92,
        capacity_litres=30000,
        current_litres=10000,
    )

    result = svc.check_volume(tanker_volume_litres=15000, tank=tank)
    assert result.passed
    assert result.available_space_litres == pytest.approx(30000 * 0.95 - 10000)
    assert result.tanker_volume_litres == 15000
    assert result.overflow_litres == 0


def test_volume_insufficient() -> None:
    s = Settings()
    s.volume_safety_margin_ratio = 0.05
    svc = VolumeSafetyService(s)

    tank = UndergroundTank(
        tank_id="T1",
        fuel_grade=FuelGrade.GRADE_92,
        capacity_litres=30000,
        current_litres=10000,
    )

    result = svc.check_volume(tanker_volume_litres=20000, tank=tank)
    assert not result.passed
    available = 30000 * 0.95 - 10000
    assert result.overflow_litres == pytest.approx(20000 - available)


def test_zero_volume() -> None:
    s = Settings()
    svc = VolumeSafetyService(s)

    tank = UndergroundTank(
        tank_id="T1",
        fuel_grade=FuelGrade.GRADE_92,
        capacity_litres=30000,
        current_litres=10000,
    )

    result = svc.check_volume(tanker_volume_litres=0, tank=tank)
    assert not result.passed


def test_overflow_message() -> None:
    s = Settings()
    svc = VolumeSafetyService(s)

    msg = svc.get_overflow_voice_message(1500)
    assert "油罐装不下" in msg
    assert "禁止卸油" in msg
    assert "1500" in msg


def test_available_space_calculation() -> None:
    tank = UndergroundTank(
        tank_id="T1",
        fuel_grade=FuelGrade.GRADE_92,
        capacity_litres=30000,
        current_litres=12000,
    )

    space = tank.available_space_litres(safety_margin_ratio=0.05)
    assert space == pytest.approx(30000 * 0.95 - 12000)

    space_no_margin = tank.available_space_litres(safety_margin_ratio=0.0)
    assert space_no_margin == pytest.approx(18000)


import pytest
