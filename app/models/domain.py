from datetime import datetime
from enum import Enum
from typing import Optional
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class FuelGrade(str, Enum):
    GRADE_92 = "92号"
    GRADE_95 = "95号"
    GRADE_98 = "98号"
    DIESEL_0 = "0号柴油"


class ClampStatus(str, Enum):
    DETACHED = "detached"
    ATTACHED_SAFE = "attached_safe"
    ATTACHED_UNSAFE = "attached_unsafe"


class ValveState(str, Enum):
    LOCKED = "locked"
    UNLOCKED = "unlocked"
    EMERGENCY_LOCKED = "emergency_locked"


class UnloadStage(str, Enum):
    IDLE = "idle"
    CLAMP_CHECK = "clamp_check"
    FUEL_MATCH = "fuel_match"
    VOLUME_CHECK = "volume_check"
    VALVE_UNLOCK = "valve_unlock"
    UNLOADING = "unloading"
    COMPLETED = "completed"
    ABORTED = "aborted"


class StaticClampReading(BaseModel):
    clamp_id: str
    resistance_ohm: float
    timestamp: datetime = Field(default_factory=datetime.now)


class UndergroundTank(BaseModel):
    tank_id: str
    fuel_grade: FuelGrade
    capacity_litres: float
    current_litres: float = 0.0

    def available_space_litres(self, safety_margin_ratio: float = 0.05) -> float:
        return self.capacity_litres * (1.0 - safety_margin_ratio) - self.current_litres


class TankerInfo(BaseModel):
    tanker_id: str
    fuel_grade: FuelGrade
    rfid_chip_id: str
    fuel_volume_litres: float = 0.0


class VolumeCheckResult(BaseModel):
    passed: bool
    tanker_volume_litres: float
    available_space_litres: float
    overflow_litres: float = 0.0


class AlarmMessage(BaseModel):
    message_id: UUID = Field(default_factory=uuid4)
    text: str
    location: str = "unload_hall"
    volume: int = 80
    repeat: int = 3
    issued_at: datetime = Field(default_factory=datetime.now)


class ValveCommand(BaseModel):
    valve_id: str
    target_state: ValveState
    command_id: UUID = Field(default_factory=uuid4)
    issued_at: datetime = Field(default_factory=datetime.now)
    reason: str = ""


class ValveStatus(BaseModel):
    valve_id: str
    current_state: ValveState
    last_command_id: Optional[UUID] = None
    updated_at: datetime = Field(default_factory=datetime.now)


class UnloadSession(BaseModel):
    session_id: UUID = Field(default_factory=uuid4)
    tanker: TankerInfo
    target_tank: UndergroundTank
    stage: UnloadStage = UnloadStage.IDLE
    clamp_status: ClampStatus = ClampStatus.DETACHED
    latest_resistance_ohm: Optional[float] = None
    fuel_match_passed: bool = False
    volume_check_passed: bool = False
    available_space_litres: Optional[float] = None
    valve_state: ValveState = ValveState.LOCKED
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    abort_reason: str = ""
    audit_log: list = Field(default_factory=list)

    def add_log(self, message: str) -> None:
        entry = f"[{datetime.now().isoformat()}] {message}"
        self.audit_log.append(entry)
