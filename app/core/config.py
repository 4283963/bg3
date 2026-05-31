from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "油站卸油安全监控系统"
    static_clamp_min_resistance_ohm: float = 1.0
    static_clamp_max_resistance_ohm: float = 10.0
    clamp_staleness_threshold_sec: float = 3.0
    volume_safety_margin_ratio: float = 0.05
    valve_service_url: str = "http://localhost:9001"
    alarm_service_url: str = "http://localhost:9002"
    iot_poll_interval_ms: int = 500
    emergency_lock_timeout_ms: int = 3000
    alarm_timeout_ms: int = 3000

    model_config = {"env_prefix": "FUEL_", "env_file": ".env"}
