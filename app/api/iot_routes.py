from __future__ import annotations

from fastapi import APIRouter, HTTPException
from uuid import UUID

from app.models.domain import StaticClampReading
from app.models.schemas import IotClampData, RfidFuelData
from app.services.orchestrator import UnloadOrchestrator

router = APIRouter(prefix="/api/v1/iot", tags=["IoT数据接收"])

_orchestrator: UnloadOrchestrator | None = None


def set_orchestrator(orch: UnloadOrchestrator) -> None:
    global _orchestrator
    _orchestrator = orch


def _get_orchestrator() -> UnloadOrchestrator:
    if _orchestrator is None:
        raise RuntimeError("Orchestrator not initialized")
    return _orchestrator


@router.post("/clamp/{session_id}", summary="接收静电夹IoT数据")
async def receive_clamp_data(session_id: UUID, data: IotClampData) -> dict:
    orch = _get_orchestrator()
    try:
        reading = StaticClampReading(
            clamp_id=data.clamp_id,
            resistance_ohm=data.resistance_ohm,
            timestamp=data.timestamp,
        )
        session = await orch.process_clamp_reading(
            session_id=session_id,
            reading=reading,
            valve_id=f"VALVE-{session_id.hex[:8]}",
        )
        return {
            "session_id": str(session.session_id),
            "stage": session.stage.value,
            "clamp_status": session.clamp_status.value,
            "latest_resistance_ohm": session.latest_resistance_ohm,
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/rfid/{session_id}", summary="接收RFID油品数据")
async def receive_rfid_data(session_id: UUID, data: RfidFuelData) -> dict:
    orch = _get_orchestrator()
    try:
        session = await orch.process_rfid_data(
            session_id=session_id,
            rfid_data=data,
            valve_id=f"VALVE-{session_id.hex[:8]}",
        )
        return {
            "session_id": str(session.session_id),
            "stage": session.stage.value,
            "fuel_match_passed": session.fuel_match_passed,
            "valve_state": session.valve_state.value,
            "abort_reason": session.abort_reason,
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
