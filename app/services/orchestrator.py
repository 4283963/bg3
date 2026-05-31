from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Dict, Optional
from uuid import UUID

from app.models.domain import (
    AlarmMessage,
    ClampStatus,
    FuelGrade,
    StaticClampReading,
    TankerInfo,
    UndergroundTank,
    UnloadSession,
    UnloadStage,
    ValveState,
    VolumeCheckResult,
)
from app.models.schemas import RfidFuelData
from app.services.alarm_service import AlarmService
from app.services.clamp_service import StaticClampService
from app.services.fuel_match_service import FuelMatchService
from app.services.valve_service import ValveControlService
from app.services.volume_service import VolumeSafetyService

logger = logging.getLogger(__name__)


class _SessionBinding:
    __slots__ = ("session_id", "clamp_id", "valve_id")

    def __init__(self, session_id: UUID, clamp_id: str, valve_id: str) -> None:
        self.session_id = session_id
        self.clamp_id = clamp_id
        self.valve_id = valve_id


class UnloadOrchestrator:
    def __init__(
        self,
        clamp_service: StaticClampService,
        fuel_match_service: FuelMatchService,
        valve_service: ValveControlService,
        volume_service: VolumeSafetyService,
        alarm_service: AlarmService,
    ) -> None:
        self._clamp = clamp_service
        self._fuel = fuel_match_service
        self._valve = valve_service
        self._volume = volume_service
        self._alarm = alarm_service
        self._sessions: Dict[UUID, UnloadSession] = {}
        self._tanker_sessions: Dict[str, UUID] = {}
        self._clamp_bindings: Dict[str, _SessionBinding] = {}
        self._session_lock = asyncio.Lock()

        self._clamp.register_callback(self._on_clamp_alert)

    async def start_unload(
        self,
        tanker_id: str,
        rfid_chip_id: str,
        target_tank_id: str,
        valve_id: str,
        fuel_volume_litres: float,
        clamp_id: str = "",
    ) -> UnloadSession:
        tank = self._fuel.get_tank(target_tank_id)
        if tank is None:
            raise ValueError(f"目标油罐 {target_tank_id} 不存在")

        if fuel_volume_litres <= 0:
            raise ValueError("油罐车油量必须大于0")

        if not clamp_id:
            clamp_id = f"CLAMP-{tanker_id}"

        session = UnloadSession(
            tanker=TankerInfo(
                tanker_id=tanker_id,
                fuel_grade=tank.fuel_grade,
                rfid_chip_id=rfid_chip_id,
                fuel_volume_litres=fuel_volume_litres,
            ),
            target_tank=tank,
            stage=UnloadStage.CLAMP_CHECK,
            started_at=datetime.now(),
        )
        session.add_log(
            f"卸油会话创建, 油罐车={tanker_id}, 油量={fuel_volume_litres:.0f}L, "
            f"目标罐={target_tank_id}, 静电夹={clamp_id}"
        )

        async with self._session_lock:
            self._sessions[session.session_id] = session
            self._tanker_sessions[tanker_id] = session.session_id
            self._clamp_bindings[clamp_id] = _SessionBinding(
                session_id=session.session_id,
                clamp_id=clamp_id,
                valve_id=valve_id,
            )

        return session

    async def process_clamp_reading(
        self, session_id: UUID, reading: StaticClampReading, valve_id: str
    ) -> UnloadSession:
        clamp_status = await self._clamp.ingest_reading(reading)

        async with self._session_lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"会话 {session_id} 不存在")

        if session.stage not in (UnloadStage.CLAMP_CHECK, UnloadStage.UNLOADING):
            session.add_log(f"收到静电夹数据但当前阶段={session.stage.value}, 忽略")
            return session

        return await self._apply_clamp_status(session, clamp_status, reading.resistance_ohm, valve_id)

    async def _on_clamp_alert(self, clamp_id: str, new_status: ClampStatus, resistance: float) -> None:
        binding = self._clamp_bindings.get(clamp_id)
        if binding is None:
            return

        async with self._session_lock:
            session = self._sessions.get(binding.session_id)
        if session is None:
            return

        if session.stage not in (UnloadStage.CLAMP_CHECK, UnloadStage.UNLOADING):
            return

        logger.critical(
            "看门狗回调触发! 静电夹=%s 状态→%s, 会话=%s",
            clamp_id, new_status.value, session.session_id,
        )
        await self._apply_clamp_status(session, new_status, resistance, binding.valve_id)

    async def _apply_clamp_status(
        self,
        session: UnloadSession,
        clamp_status: ClampStatus,
        resistance: float,
        valve_id: str,
    ) -> UnloadSession:
        session.clamp_status = clamp_status
        session.latest_resistance_ohm = resistance

        if clamp_status == ClampStatus.ATTACHED_SAFE:
            session.add_log(f"静电夹安全: 电阻={resistance:.2f}Ω, 进入油品匹配阶段")
            if session.stage == UnloadStage.CLAMP_CHECK:
                session.stage = UnloadStage.FUEL_MATCH
        elif clamp_status == ClampStatus.ATTACHED_UNSAFE:
            session.add_log(f"静电夹不安全: 电阻={resistance:.2f}Ω, 流程中止")
            if session.stage == UnloadStage.UNLOADING:
                await self._emergency_abort(
                    session, valve_id, f"卸油中静电夹电阻超标: {resistance:.2f}Ω"
                )
            else:
                session.stage = UnloadStage.ABORTED
                session.abort_reason = f"静电夹电阻={resistance:.2f}Ω不在安全范围"
        elif clamp_status == ClampStatus.DETACHED:
            session.add_log("静电夹脱落!")
            if session.stage == UnloadStage.UNLOADING:
                await self._emergency_abort(session, valve_id, "卸油中静电夹脱落")
            else:
                session.stage = UnloadStage.ABORTED
                session.abort_reason = "静电夹未夹紧或已脱落"

        return session

    async def process_rfid_data(
        self, session_id: UUID, rfid_data: RfidFuelData, valve_id: str
    ) -> UnloadSession:
        async with self._session_lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"会话 {session_id} 不存在")

        if session.stage != UnloadStage.FUEL_MATCH:
            session.add_log(f"收到RFID数据但当前阶段={session.stage.value}, 忽略")
            return session

        session.tanker.fuel_grade = rfid_data.fuel_grade
        session.add_log(
            f"RFID读取油罐车油品: {rfid_data.fuel_grade.value}, "
            f"目标罐油品: {session.target_tank.fuel_grade.value}"
        )

        match_result = self._fuel.match(rfid_data.fuel_grade, session.target_tank.tank_id)
        session.fuel_match_passed = match_result.passed

        if match_result.passed:
            session.add_log("油品匹配通过, 进入容积安全检查")
            session.stage = UnloadStage.VOLUME_CHECK
            await self._check_volume_and_proceed(session, valve_id)
        else:
            mismatch_desc = (
                f"油品不匹配! 油罐车={match_result.tanker_grade.value}, "
                f"地底罐={match_result.tank_grade.value}"
            )
            session.add_log(f"⚠️ {mismatch_desc}, 紧急锁死!")
            await self._emergency_abort(session, valve_id, mismatch_desc)

        return session

    async def _check_volume_and_proceed(self, session: UnloadSession, valve_id: str) -> None:
        volume_result = self._volume.check_volume(
            tanker_volume_litres=session.tanker.fuel_volume_litres,
            tank=session.target_tank,
        )
        session.volume_check_passed = volume_result.passed
        session.available_space_litres = volume_result.available_space_litres

        if volume_result.passed:
            session.add_log(
                f"容积检查通过: 油罐车={volume_result.tanker_volume_litres:.0f}L, "
                f"剩余空间={volume_result.available_space_litres:.0f}L, "
                f"准备解锁阀门"
            )
            session.stage = UnloadStage.VALVE_UNLOCK
            await self._try_unlock_valve(session, valve_id)
        else:
            overflow_msg = (
                f"容积不足! 油罐车={volume_result.tanker_volume_litres:.0f}L, "
                f"剩余空间={volume_result.available_space_litres:.0f}L, "
                f"溢出={volume_result.overflow_litres:.0f}L"
            )
            session.add_log(f"⚠️ {overflow_msg}, 触发警报!")
            alarm_msg = await self._alarm.play_overflow_alert(
                overflow_litres=volume_result.overflow_litres,
                location="unload_hall",
            )
            session.add_log(f"警报器语音播报已触发, message_id={alarm_msg.message_id}")
            session.stage = UnloadStage.ABORTED
            session.abort_reason = overflow_msg

    async def _try_unlock_valve(self, session: UnloadSession, valve_id: str) -> None:
        clamp_safe = await self._clamp.is_safe(
            self._find_clamp_id(session.session_id) or valve_id
        )
        if not clamp_safe or session.clamp_status != ClampStatus.ATTACHED_SAFE:
            session.add_log("尝试解锁阀门但静电夹仍不安全, 操作拒绝")
            session.stage = UnloadStage.ABORTED
            session.abort_reason = "解锁时静电夹检测不通过"
            return

        if not session.volume_check_passed:
            session.add_log("尝试解锁阀门但容积检查未通过, 操作拒绝")
            session.stage = UnloadStage.ABORTED
            session.abort_reason = "解锁时容积检查不通过"
            return

        if not session.fuel_match_passed:
            session.add_log("尝试解锁阀门但油品匹配未通过, 操作拒绝")
            session.stage = UnloadStage.ABORTED
            session.abort_reason = "解锁时油品匹配不通过"
            return

        status = await self._valve.unlock(
            valve_id, reason=f"卸油会话 {session.session_id} 全部安全检查通过"
        )
        if status.current_state == ValveState.UNLOCKED:
            session.valve_state = ValveState.UNLOCKED
            session.stage = UnloadStage.UNLOADING
            session.add_log("阀门已解锁, 开始卸油")
        else:
            session.add_log(f"阀门解锁失败, 当前状态={status.current_state.value}")
            session.stage = UnloadStage.ABORTED
            session.abort_reason = "阀门解锁失败"

    async def _emergency_abort(
        self, session: UnloadSession, valve_id: str, reason: str
    ) -> None:
        session.add_log(f"紧急中止! 原因: {reason}")
        session.abort_reason = reason
        session.stage = UnloadStage.ABORTED
        session.finished_at = datetime.now()

        result = await self._valve.emergency_lock(
            valve_id, reason=f"紧急锁死: {reason}"
        )
        session.valve_state = result.result
        session.add_log(f"紧急锁死指令已下发, 阀门状态={result.result.value}")

    async def complete_unload(self, session_id: UUID, valve_id: str) -> UnloadSession:
        async with self._session_lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"会话 {session_id} 不存在")
        if session.stage != UnloadStage.UNLOADING:
            raise ValueError("当前不在卸油状态, 无法完成")

        await self._valve.lock(valve_id, reason="卸油完成, 正常锁阀")
        session.valve_state = ValveState.LOCKED
        session.stage = UnloadStage.COMPLETED
        session.finished_at = datetime.now()
        session.add_log("卸油完成, 阀门已正常锁闭")

        self._clamp_bindings.pop(self._find_clamp_id(session_id) or "", None)
        return session

    def get_session(self, session_id: UUID) -> Optional[UnloadSession]:
        return self._sessions.get(session_id)

    def get_session_by_tanker(self, tanker_id: str) -> Optional[UnloadSession]:
        sid = self._tanker_sessions.get(tanker_id)
        if sid is None:
            return None
        return self._sessions.get(sid)

    def _find_clamp_id(self, session_id: UUID) -> Optional[str]:
        for cid, binding in self._clamp_bindings.items():
            if binding.session_id == session_id:
                return cid
        return None
