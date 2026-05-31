from app.models.domain import FuelGrade, UndergroundTank
from app.services.fuel_match_service import FuelMatchService


def test_matching_grades() -> None:
    svc = FuelMatchService()
    svc.register_tank(
        UndergroundTank(tank_id="T1", fuel_grade=FuelGrade.GRADE_92, capacity_litres=30000)
    )
    result = svc.match(FuelGrade.GRADE_92, "T1")
    assert result.passed
    assert result.tanker_grade == FuelGrade.GRADE_92
    assert result.tank_grade == FuelGrade.GRADE_92


def test_mismatching_grades() -> None:
    svc = FuelMatchService()
    svc.register_tank(
        UndergroundTank(tank_id="T1", fuel_grade=FuelGrade.GRADE_95, capacity_litres=30000)
    )
    result = svc.match(FuelGrade.GRADE_92, "T1")
    assert not result.passed
    assert result.tanker_grade == FuelGrade.GRADE_92
    assert result.tank_grade == FuelGrade.GRADE_95


def test_nonexistent_tank() -> None:
    svc = FuelMatchService()
    result = svc.match(FuelGrade.GRADE_92, "NOPE")
    assert not result.passed


def test_diesel_matching() -> None:
    svc = FuelMatchService()
    svc.register_tank(
        UndergroundTank(tank_id="TD", fuel_grade=FuelGrade.DIESEL_0, capacity_litres=40000)
    )
    result = svc.match(FuelGrade.DIESEL_0, "TD")
    assert result.passed
