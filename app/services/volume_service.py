from __future__ import annotations

import logging

from app.core.config import Settings
from app.models.domain import UndergroundTank, VolumeCheckResult

logger = logging.getLogger(__name__)


class VolumeSafetyService:
    def __init__(self, settings: Settings) -> None:
        self._safety_margin_ratio = settings.volume_safety_margin_ratio

    def check_volume(
        self,
        tanker_volume_litres: float,
        tank: UndergroundTank,
    ) -> VolumeCheckResult:
        if tanker_volume_litres <= 0:
            logger.warning("油罐车油量异常: %.2f 升", tanker_volume_litres)
            return VolumeCheckResult(
                passed=False,
                tanker_volume_litres=tanker_volume_litres,
                available_space_litres=0.0,
                overflow_litres=tanker_volume_litres,
            )

        available = tank.available_space_litres(self._safety_margin_ratio)
        overflow = tanker_volume_litres - available

        if overflow > 0:
            logger.critical(
                "⚠️ 容积不足! 油罐车=%.2fL, 剩余空间=%.2fL, 溢出=%.2fL (安全余量%.1f%%)",
                tanker_volume_litres, available, overflow, self._safety_margin_ratio * 100,
            )
            return VolumeCheckResult(
                passed=False,
                tanker_volume_litres=tanker_volume_litres,
                available_space_litres=available,
                overflow_litres=overflow,
            )

        logger.info(
            "容积检查通过: 油罐车=%.2fL, 剩余空间=%.2fL, 富余=%.2fL (安全余量%.1f%%)",
            tanker_volume_litres, available, -overflow, self._safety_margin_ratio * 100,
        )
        return VolumeCheckResult(
            passed=True,
            tanker_volume_litres=tanker_volume_litres,
            available_space_litres=available,
            overflow_litres=0.0,
        )

    def get_overflow_voice_message(self, overflow_litres: float) -> str:
        return f"油罐装不下，禁止卸油！油罐车装了{overflow_litres:.0f}升油，装进去会溢出来！"