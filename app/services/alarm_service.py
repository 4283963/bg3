from __future__ import annotations

import logging
from uuid import UUID

import httpx

from app.core.config import Settings
from app.models.domain import AlarmMessage

logger = logging.getLogger(__name__)


class AlarmService:
    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.alarm_service_url
        self._timeout = settings.alarm_timeout_ms / 1000.0

    async def play_voice(self, text: str, location: str = "unload_hall") -> AlarmMessage:
        message = AlarmMessage(
            text=text,
            location=location,
            volume=100,
            repeat=3,
        )

        logger.critical(
            "警报器语音播报 [%s]: %s",
            message.location,
            message.text,
        )

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/api/v1/alarm/play",
                    json=message.model_dump(mode="json"),
                )
                resp.raise_for_status()
                data = resp.json()
                message.message_id = UUID(data.get("message_id", str(message.message_id)))
                logger.info("警报器服务响应成功, message_id=%s", message.message_id)
                return message
        except httpx.HTTPError as exc:
            logger.critical(
                "警报器服务不可达! 降级: 仅本地记录, message=%s. 错误: %s",
                message.text, exc,
            )
            return message

    async def play_overflow_alert(self, overflow_litres: float, location: str = "unload_hall") -> AlarmMessage:
        text = f"油罐装不下，禁止卸油！还多了{overflow_litres:.0f}升，装进去会溢出来！"
        return await self.play_voice(text, location)

    async def play_custom_alert(self, text: str, location: str = "unload_hall") -> AlarmMessage:
        return await self.play_voice(text, location)
