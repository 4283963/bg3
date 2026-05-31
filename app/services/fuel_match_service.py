from __future__ import annotations

import logging

from app.models.domain import FuelGrade, UndergroundTank

logger = logging.getLogger(__name__)


class FuelMatchResult:
    def __init__(self, passed: bool, tanker_grade: FuelGrade, tank_grade: FuelGrade) -> None:
        self.passed = passed
        self.tanker_grade = tanker_grade
        self.tank_grade = tank_grade

    def __bool__(self) -> bool:
        return self.passed


class FuelMatchService:
    def __init__(self, tanks: dict[str, UndergroundTank] | None = None) -> None:
        self._tanks: dict[str, UndergroundTank] = tanks or {}

    def register_tank(self, tank: UndergroundTank) -> None:
        self._tanks[tank.tank_id] = tank
        logger.info("注册地底油罐 %s, 油品: %s", tank.tank_id, tank.fuel_grade.value)

    def match(self, tanker_fuel_grade: FuelGrade, target_tank_id: str) -> FuelMatchResult:
        tank = self._tanks.get(target_tank_id)
        if tank is None:
            logger.error("目标油罐 %s 不存在", target_tank_id)
            return FuelMatchResult(
                passed=False,
                tanker_grade=tanker_fuel_grade,
                tank_grade=tanker_fuel_grade,
            )

        passed = tanker_fuel_grade == tank.fuel_grade
        if passed:
            logger.info(
                "油品匹配通过: 油罐车[%s] → 地底罐[%s]",
                tanker_fuel_grade.value,
                tank.fuel_grade.value,
            )
        else:
            logger.critical(
                "⚠️ 油品不匹配! 油罐车[%s] → 地底罐[%s], 必须紧急锁死!",
                tanker_fuel_grade.value,
                tank.fuel_grade.value,
            )
        return FuelMatchResult(
            passed=passed,
            tanker_grade=tanker_fuel_grade,
            tank_grade=tank.fuel_grade,
        )

    def get_tank(self, tank_id: str) -> UndergroundTank | None:
        return self._tanks.get(tank_id)
