from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Callable, Coroutine, Deque, Dict, List, Optional, Tuple

from app.core.config import Settings
from app.models.domain import ClampStatus, StaticClampReading

logger = logging.getLogger(__name__)

ClampAlertCallback = Callable[[str, ClampStatus, float], Coroutine[None, None, None]]


class _ClampState:
    __slots__ = ("reading", "status", "last_seen_ts", "history")

    def __init__(self, reading: StaticClampReading, status: ClampStatus) -> None:
        self.reading = reading
        self.status = status
        self.last_seen_ts = time.monotonic()
        self.history: Deque[Tuple[float, ClampStatus]] = deque(maxlen=60)
        self.history.append((reading.resistance_ohm, status))


class StaticClampService:
    def __init__(self, settings: Settings) -> None:
        self._min = settings.static_clamp_min_resistance_ohm
        self._max = settings.static_clamp_max_resistance_ohm
        self._staleness_threshold_sec = settings.clamp_staleness_threshold_sec
        self._poll_interval_sec = settings.iot_poll_interval_ms / 1000.0

        self._lock = asyncio.Lock()
        self._write_buffer: Dict[str, StaticClampReading] = {}
        self._states: Dict[str, _ClampState] = {}
        self._snapshots: Dict[str, _ClampState] = {}

        self._callbacks: List[ClampAlertCallback] = []
        self._watchdog_task: Optional[asyncio.Task] = None
        self._running = False

    def register_callback(self, cb: ClampAlertCallback) -> None:
        self._callbacks.append(cb)

    async def start_watchdog(self) -> None:
        if self._running:
            return
        self._running = True
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())
        logger.info("静电夹看门狗已启动, 轮询间隔=%.1fs, 超时阈值=%.1fs", self._poll_interval_sec, self._staleness_threshold_sec)

    async def stop_watchdog(self) -> None:
        self._running = False
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
            self._watchdog_task = None
        logger.info("静电夹看门狗已停止")

    async def ingest_reading(self, reading: StaticClampReading) -> ClampStatus:
        async with self._lock:
            self._write_buffer[reading.clamp_id] = reading

        status = self._evaluate(reading.resistance_ohm)
        prev_status: Optional[ClampStatus] = None
        async with self._lock:
            old = self._states.get(reading.clamp_id)
            if old is not None:
                prev_status = old.status

            new_state = _ClampState(reading, status)
            if old is not None:
                new_state.history = old.history
                new_state.history.append((reading.resistance_ohm, status))
            self._states[reading.clamp_id] = new_state

            self._snapshots[reading.clamp_id] = _ClampState(
                StaticClampReading(
                    clamp_id=reading.clamp_id,
                    resistance_ohm=reading.resistance_ohm,
                    timestamp=reading.timestamp,
                ),
                status,
            )
            self._snapshots[reading.clamp_id].last_seen_ts = new_state.last_seen_ts
            self._write_buffer.pop(reading.clamp_id, None)

        if prev_status is not None and prev_status != status:
            logger.warning(
                "静电夹 %s 状态变更: %s → %s (电阻=%.2fΩ)",
                reading.clamp_id, prev_status.value, status.value, reading.resistance_ohm,
            )
            await self._fire_callbacks(reading.clamp_id, status, reading.resistance_ohm)
        elif prev_status is None:
            logger.info("静电夹 %s 首次上线: 电阻=%.2fΩ → %s", reading.clamp_id, reading.resistance_ohm, status.value)

        return status

    async def get_status(self, clamp_id: str) -> ClampStatus:
        async with self._lock:
            snap = self._snapshots.get(clamp_id)
        if snap is None:
            return ClampStatus.DETACHED
        now = time.monotonic()
        if now - snap.last_seen_ts > self._staleness_threshold_sec:
            return ClampStatus.DETACHED
        return snap.status

    async def get_resistance(self, clamp_id: str) -> Optional[float]:
        async with self._lock:
            snap = self._snapshots.get(clamp_id)
        if snap is None:
            return None
        now = time.monotonic()
        if now - snap.last_seen_ts > self._staleness_threshold_sec:
            return None
        return snap.reading.resistance_ohm

    async def is_safe(self, clamp_id: str) -> bool:
        status = await self.get_status(clamp_id)
        return status == ClampStatus.ATTACHED_SAFE

    async def get_history(self, clamp_id: str) -> List[Tuple[float, ClampStatus]]:
        async with self._lock:
            state = self._states.get(clamp_id)
        if state is None:
            return []
        return list(state.history)

    async def _watchdog_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self._poll_interval_sec)
            await self._check_staleness()

    async def _check_staleness(self) -> None:
        now = time.monotonic()
        clamp_ids: List[str]
        async with self._lock:
            clamp_ids = list(self._snapshots.keys())

        for cid in clamp_ids:
            async with self._lock:
                snap = self._snapshots.get(cid)
                state = self._states.get(cid)
            if snap is None or state is None:
                continue

            elapsed = now - snap.last_seen_ts
            if elapsed > self._staleness_threshold_sec and snap.status != ClampStatus.DETACHED:
                logger.critical(
                    "静电夹 %s 数据超时(%.1fs > %.1fs), 判定为脱落!",
                    cid, elapsed, self._staleness_threshold_sec,
                )
                async with self._lock:
                    state.status = ClampStatus.DETACHED
                    new_snap = _ClampState(
                        StaticClampReading(
                            clamp_id=cid,
                            resistance_ohm=snap.reading.resistance_ohm,
                            timestamp=snap.reading.timestamp,
                        ),
                        ClampStatus.DETACHED,
                    )
                    new_snap.last_seen_ts = snap.last_seen_ts
                    self._snapshots[cid] = new_snap

                await self._fire_callbacks(cid, ClampStatus.DETACHED, snap.reading.resistance_ohm)

    async def _fire_callbacks(self, clamp_id: str, status: ClampStatus, resistance: float) -> None:
        for cb in self._callbacks:
            try:
                await cb(clamp_id, status, resistance)
            except Exception:
                logger.exception("静电夹回调执行异常, clamp_id=%s", clamp_id)

    def _evaluate(self, resistance: float) -> ClampStatus:
        if self._min <= resistance <= self._max:
            return ClampStatus.ATTACHED_SAFE
        return ClampStatus.ATTACHED_UNSAFE
