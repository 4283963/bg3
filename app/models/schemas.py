from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.domain import ClampStatus, FuelGrade, UnloadStage, ValveState


class IotClampData(BaseModel):
    clamp_id: str
    resistance_ohm: float
    timestamp: datetime = Field(default_factory=datetime.now)


class RfidFuelData(BaseModel):
    rfid_chip_id: str
    fuel_grade: FuelGrade
    tanker_id: str
    timestamp: datetime = Field(default_factory=datetime.now)


class UnloadRequest(BaseModel):
    tanker_id: str
    rfid_chip_id: str
    target_tank_id: str
    fuel_volume_litres: float


class UnloadStatusResponse(BaseModel):
    session_id: UUID
    tanker_id: str
    target_tank_id: str
    stage: UnloadStage
    clamp_status: ClampStatus
    latest_resistance_ohm: Optional[float]
    fuel_match_passed: bool
    volume_check_passed: bool
    available_space_litres: Optional[float]
    fuel_volume_litres: float
    valve_state: ValveState
    abort_reason: str


class EmergencyLockRequest(BaseModel):
    session_id: UUID
    valve_id: str
    reason: str


class EmergencyLockResponse(BaseModel):
    valve_id: str
    command_id: UUID
    result: ValveState
