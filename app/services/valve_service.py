from __future__ import annotations

import logging
from uuid import UUID

import httpx

from app.core.config import Settings
from app.models.domain import ValveCommand, ValveState, ValveStatus
from app.models.schemas import EmergencyLockResponse

logger = logging.getLogger(__name__)


class ValveControlService:
    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.valve_service_url
        self._timeout = settings.emergency_lock_timeout_ms / 1000.0
        self._valve_states: dict[str, ValveStatus] = {}

    async def unlock(self, valve_id: str, reason: str = "") -> ValveStatus:
        command = ValveCommand(
            valve_id=valve_id,
            target_state=ValveState.UNLOCKED,
            reason=reason,
        )
        return await self._send_command(command)

    async def emergency_lock(self, valve_id: str, reason: str = "") -> EmergencyLockResponse:
        logger.critical("紧急锁死阀门 %s, 原因: %s", valve_id, reason)
        command = ValveCommand(
            valve_id=valve_id,
            target_state=ValveState.EMERGENCY_LOCKED,
            reason=reason,
        )
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/api/v1/valve/command",
                    json=command.model_dump(mode="json"),
                )
                resp.raise_for_status()
                data = resp.json()
                result_state = ValveState(data.get("result", ValveState.EMERGENCY_LOCKED.value))
                self._update_local(valve_id, result_state, command.command_id)
                return EmergencyLockResponse(
                    valve_id=valve_id,
                    command_id=command.command_id,
                    result=result_state,
                )
        except httpx.HTTPError as exc:
            logger.critical(
                "跨服务紧急锁死阀门 %s 失败! 降级为本地强制锁死. 错误: %s",
                valve_id,
                exc,
            )
            self._update_local(valve_id, ValveState.EMERGENCY_LOCKED, command.command_id)
            return EmergencyLockResponse(
                valve_id=valve_id,
                command_id=command.command_id,
                result=ValveState.EMERGENCY_LOCKED,
            )

    async def lock(self, valve_id: str, reason: str = "") -> ValveStatus:
        command = ValveCommand(
            valve_id=valve_id,
            target_state=ValveState.LOCKED,
            reason=reason,
        )
        return await self._send_command(command)

    async def _send_command(self, command: ValveCommand) -> ValveStatus:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/api/v1/valve/command",
                    json=command.model_dump(mode="json"),
                )
                resp.raise_for_status()
                data = resp.json()
                state = ValveState(data.get("current_state", command.target_state.value))
                return self._update_local(command.valve_id, state, command.command_id)
        except httpx.HTTPError:
            logger.warning("阀门服务不可达, 本地记录指令: %s", command.target_state.value)
            return self._update_local(
                command.valve_id, command.target_state, command.command_id
            )

    def _update_local(
        self, valve_id: str, state: ValveState, command_id: UUID
    ) -> ValveStatus:
        from datetime import datetime

        status = ValveStatus(
            valve_id=valve_id,
            current_state=state,
            last_command_id=command_id,
            updated_at=datetime.now(),
        )
        self._valve_states[valve_id] = status
        return status

    def get_status(self, valve_id: str) -> ValveStatus | None:
        return self._valve_states.get(valve_id)
