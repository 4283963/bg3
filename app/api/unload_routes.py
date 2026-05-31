from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException

from app.models.schemas import UnloadRequest, UnloadStatusResponse
from app.services.orchestrator import UnloadOrchestrator

router = APIRouter(prefix="/api/v1/unload", tags=["卸油流程控制"])

_orchestrator: UnloadOrchestrator | None = None


def set_orchestrator(orch: UnloadOrchestrator) -> None:
    global _orchestrator
    _orchestrator = orch


def _get_orchestrator() -> UnloadOrchestrator:
    if _orchestrator is None:
        raise RuntimeError("Orchestrator not initialized")
    return _orchestrator


@router.post("/start", summary="发起卸油流程")
async def start_unload(req: UnloadRequest) -> dict:
    orch = _get_orchestrator()
    try:
        session = await orch.start_unload(
            tanker_id=req.tanker_id,
            rfid_chip_id=req.rfid_chip_id,
            target_tank_id=req.target_tank_id,
            valve_id=f"VALVE-{req.tanker_id}",
            fuel_volume_litres=req.fuel_volume_litres,
        )
        return {
            "session_id": str(session.session_id),
            "stage": session.stage.value,
            "fuel_volume_litres": req.fuel_volume_litres,
            "message": "卸油流程已启动, 等待静电夹检测",
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{session_id}/status", summary="查询卸油会话状态")
async def get_unload_status(session_id: UUID) -> UnloadStatusResponse:
    orch = _get_orchestrator()
    session = orch.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    return UnloadStatusResponse(
        session_id=session.session_id,
        tanker_id=session.tanker.tanker_id,
        target_tank_id=session.target_tank.tank_id,
        stage=session.stage,
        clamp_status=session.clamp_status,
        latest_resistance_ohm=session.latest_resistance_ohm,
        fuel_match_passed=session.fuel_match_passed,
        volume_check_passed=session.volume_check_passed,
        available_space_litres=session.available_space_litres,
        fuel_volume_litres=session.tanker.fuel_volume_litres,
        valve_state=session.valve_state,
        abort_reason=session.abort_reason,
    )


@router.post("/{session_id}/complete", summary="完成卸油, 正常锁阀")
async def complete_unload(session_id: UUID) -> dict:
    orch = _get_orchestrator()
    try:
        session = await orch.complete_unload(
            session_id=session_id,
            valve_id=f"VALVE-{session_id.hex[:8]}",
        )
        return {
            "session_id": str(session.session_id),
            "stage": session.stage.value,
            "valve_state": session.valve_state.value,
            "message": "卸油完成, 阀门已锁闭",
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{session_id}/audit-log", summary="查询卸油会话审计日志")
async def get_audit_log(session_id: UUID) -> dict:
    orch = _get_orchestrator()
    session = orch.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"session_id": str(session_id), "audit_log": session.audit_log}
