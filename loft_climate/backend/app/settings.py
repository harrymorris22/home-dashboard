from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR.parent / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Weather provider: "met_no" (default, free, no key) or "owm" (legacy,
    # paid One Call 3.0). Switch in the Add-on options if needed.
    weather_provider: str = "met_no"
    # Met.no requires a User-Agent with a contact email. Format example:
    #   "loft-climate/0.8.0 ops@example.com"
    weather_user_agent: str = "loft-climate (contact-email-here@example.com)"
    owm_api_key: str = Field(default="")
    latitude: float = 51.5074
    longitude: float = -0.1278
    timezone: str = "Europe/London"

    db_path: Path = DATA_DIR / "climate.db"
    config_path: Path = DATA_DIR / "config.json"
    config_default_path: Path = DATA_DIR / "config.default.json"

    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Home Assistant integration. ha_base_url + ha_token enable the WS sensor source.
    # ha_entity_map is JSON in env (pydantic-settings parses it):
    #   {"bedroom": {"temp": "sensor.aqara_bedroom_temperature",
    #                "humidity": "sensor.aqara_bedroom_humidity"}}
    ha_base_url: str = ""
    ha_token: str = ""
    ha_entity_map: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Outdoor microclimate sensor mapping (e.g. SwitchBot meter on the building).
    # Empty means: keep using OWM forecast values.
    ha_outdoor_entities: dict[str, str] = Field(default_factory=dict)
    # Single SW glazing lux entity (Phase 2: Aqara Light Sensor T1).
    # Empty = manual scale only.
    ha_sunshine_entity: str = ""
    # Per blind-group HA cover entity mapping. Empty = manual entry only.
    # Example:
    #   {"mezz":["cover.left_office","cover.right_office"],
    #    "downstairs":["cover.downstairs_blinds"],
    #    "bedroom":["cover.left_bedroom","cover.right_bedroom"]}
    ha_blind_entities: dict[str, list[str]] = Field(default_factory=dict)
    # HA climate entity for the Salus iT500 (from a HACS Salus integration),
    # e.g. "climate.salus_it500". Empty = heating runs in advise-only form
    # and reports "entity not configured".
    ha_heating_entity: str = ""

    # Web Push (Phase 2.5).
    vapid_subject: str = "mailto:harrymorris22@gmail.com"
    vapid_keys_path: Path = DATA_DIR / "vapid_keys.json"
    # Optional Gmail app password for staleness-recovery emails (OV4).
    notify_email_smtp_password: str = ""
    notify_email_to: str = ""

    # Phase 2.6: HA → DB snapshot retention.
    # The slow-tick janitor deletes readings/sunshine/actuator_state rows
    # older than this many days, once per UTC day. History only ever shows
    # 7 days; older rows are dead weight on a Pi SD card.
    data_retention_days: int = Field(default=90, ge=7, le=3650)


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
