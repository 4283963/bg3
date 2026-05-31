from __future__ import annotations

import logging

from fastapi import FastAPI

from app.api.iot_routes import router as iot_router, set_orchestrator as set_iot_orch
from app.api.unload_routes import router as unload_router, set_orchestrator as set_unload_orch
from app.core.config import Settings
from app.models.domain import FuelGrade, UndergroundTank
from app.services.alarm_service import AlarmService
from app.services.clamp_service import StaticClampService
from app.services.fuel_match_service import FuelMatchService
from app.services.orchestrator import UnloadOrchestrator
from app.services.valve_service import ValveControlService
from app.services.volume_service import VolumeSafetyService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

settings = Settings()

clamp_svc = StaticClampService(settings)
fuel_match_svc = FuelMatchService()
valve_svc = ValveControlService(settings)
volume_svc = VolumeSafetyService(settings)
alarm_svc = AlarmService(settings)

_SAMPLE_TANKS = [
    UndergroundTank(tank_id="TANK-92-A", fuel_grade=FuelGrade.GRADE_92, capacity_litres=30000, current_litres=12000),
    UndergroundTank(tank_id="TANK-95-A", fuel_grade=FuelGrade.GRADE_95, capacity_litres=30000, current_litres=8000),
    UndergroundTank(tank_id="TANK-98-A", fuel_grade=FuelGrade.GRADE_98, capacity_litres=20000, current_litres=5000),
    UndergroundTank(tank_id="TANK-D0-A", fuel_grade=FuelGrade.DIESEL_0, capacity_litres=40000, current_litres=15000),
]
for t in _SAMPLE_TANKS:
    fuel_match_svc.register_tank(t)

orchestrator = UnloadOrchestrator(clamp_svc, fuel_match_svc, valve_svc, volume_svc, alarm_svc)

set_iot_orch(orchestrator)
set_unload_orch(orchestrator)

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="油站卸油安全监控后端系统 —— 静电夹检测 + 油品RFID匹配 + 电磁阀紧急锁死",
)


@app.on_event("startup")
async def on_startup() -> None:
    await clamp_svc.start_watchdog()


@app.on_event("shutdown")
async def on_shutdown() -> None:
    await clamp_svc.stop_watchdog()


app.include_router(unload_router)
app.include_router(iot_router)


@app.get("/health", tags=["系统"])
async def health() -> dict:
    return {"status": "ok", "service": settings.app_name}
