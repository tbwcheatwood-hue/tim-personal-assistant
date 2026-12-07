"""Validated non-secret user settings store persisted in OS user config directory."""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from bridge.adapters.homelab import HomelabAllowlistConfig
from bridge.orchestrator.gemini_provider import DEFAULT_GEMINI_MODEL, GEMINI_MODELS
from bridge.policy import (
    DEFAULT_KAYOCK_VOICE_URL,
    DEFAULT_LM_STUDIO_URL,
    DEFAULT_TEMU_BORG_URL,
    BridgeConfig,
    PolicyViolationError,
    validate_imap_host,
    validate_kayock_voice_url,
    validate_loopback_url,
    validate_tailscale_bind_host,
    validate_tailscale_peer_url,
    validate_temu_borg_url,
)
from bridge.policy_patterns import contains_secret_like_material

AVAILABLE_ADAPTERS: tuple[str, ...] = (
    "lm-studio",
    "temu-borg",
    "homelab",
    "calendar-tasks",
    "voice",
    "kayock-voice",
    "email-triage",
)
WHISPER_MODEL_RE = re.compile(r"^[a-zA-Z0-9._/-]{1,64}$")
VOICE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_SETTINGS_BYTES = 64 * 1024


def default_user_config_dir() -> Path:
    """Return cross-platform per-user configuration directory for tim-personal-assistant."""
    override = os.environ.get("BRIDGE_SETTINGS_DIR")
    if override and override.strip():
        return Path(override).expanduser()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "tim-personal-assistant"
    xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_cfg).expanduser() if xdg_cfg else (Path.home() / ".config")
    return base / "tim-personal-assistant"


def default_settings_path() -> Path:
    """Return explicit BRIDGE_SETTINGS_PATH or OS user config settings.json path."""
    raw = os.environ.get("BRIDGE_SETTINGS_PATH")
    if raw and raw.strip():
        return Path(raw).expanduser()
    return default_user_config_dir() / "settings.json"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if os.name == "posix":
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
    else:
        tmp_path.write_bytes(encoded)
    os.replace(tmp_path, path)
    if os.name == "posix":
        os.chmod(path, 0o600)


class UserSettings(BaseModel):
    """Schema for non-secret user preferences synced between Tauri UI and Python bridge."""

    model_config = ConfigDict(extra="forbid")

    default_provider: Literal["gemini", "lm-studio", "temu-borg"] = "gemini"
    default_gemini_model: str = DEFAULT_GEMINI_MODEL
    lm_studio_base_url: str = DEFAULT_LM_STUDIO_URL
    temu_borg_base_url: str = DEFAULT_TEMU_BORG_URL
    disabled_adapters: list[str] = Field(default_factory=list)
    approval_ttl_seconds: int = Field(default=120, ge=30, le=600)
    audit_retention_days: int = Field(default=30, ge=1, le=365)
    audit_max_events: int = Field(default=200, ge=50, le=5000)
    voice_input_device: str | None = None
    whisper_model: str = "base.en"
    stt_hotkey: str = "Ctrl+Shift+M"
    tts_engine: Literal["auto", "kayock-voice", "piper", "spd-say"] = "auto"
    require_tts_preview: bool = True
    kayock_voice_enabled: bool = True
    kayock_voice_mode: Literal["openai_adapter", "native"] = "openai_adapter"
    kayock_voice_base_url: str = DEFAULT_KAYOCK_VOICE_URL
    kayock_voice_default_voice: str = "father_fox"
    kayock_voice_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    kayock_voice_volume: float = Field(default=1.0, ge=0.0, le=1.0)
    kayock_voice_output_device: str | None = None
    kayock_voice_auto_speak: bool = False
    kayock_voice_rvc_memory_safe: bool = True
    theme: Literal["dark-high-contrast", "dark-slate"] = "dark-high-contrast"
    font_scale: Literal["normal", "large"] = "normal"
    launch_on_startup: bool = False
    minimize_to_tray: bool = False
    quick_summon_hotkey: str = "Alt+Space"
    alerts_enabled: bool = True
    alert_calendar_enabled: bool = True
    alert_calendar_lead_minutes: int = Field(default=15, ge=1, le=120)
    alert_cpu_temp_enabled: bool = True
    alert_cpu_temp_c: float = Field(default=85.0, ge=40.0, le=115.0)
    alert_gpu_temp_enabled: bool = True
    alert_gpu_temp_c: float = Field(default=85.0, ge=40.0, le=115.0)
    alert_disk_enabled: bool = True
    alert_disk_percent: float = Field(default=90.0, ge=50.0, le=99.0)
    alert_node_unreachable_enabled: bool = True
    alert_cooldown_minutes: int = Field(default=30, ge=1, le=1440)
    alert_quiet_hours_enabled: bool = False
    alert_quiet_start: str = "22:00"
    alert_quiet_end: str = "07:00"
    daily_briefing_enabled: bool = False
    daily_briefing_time: str = "08:30"
    # Phase 2: Local Knowledge Vault
    vault_embedding_model: str = "text-embedding-nomic-embed-text-v1.5"
    vault_chunk_size: int = Field(default=1200, ge=300, le=4000)
    # Phase 3: Smart Model Router & Usage Cost Telemetry
    routing_mode: Literal["manual", "auto_smart", "local_only_strict"] = "manual"
    routing_fallback_chain: list[Literal["temu-borg", "lm-studio", "gemini"]] = Field(
        default_factory=lambda: ["temu-borg", "lm-studio", "gemini"]
    )
    gemini_input_cost_per_1m: float = Field(default=0.35, ge=0.0, le=500.0)
    gemini_output_cost_per_1m: float = Field(default=1.05, ge=0.0, le=500.0)
    # Phase 4: Snap-to-Chat Global Hotkey
    snap_to_chat_hotkey: str = "Alt+Shift+S"
    # Phase 5: Email Triage Adapter (Disabled by Default)
    email_triage_enabled: bool = False
    email_triage_provider: Literal["imap", "gmail"] = "imap"
    email_imap_host: str = ""
    email_imap_port: int = Field(default=993, ge=1, le=65535)
    email_imap_username: str = ""
    email_imap_use_ssl: bool = True
    email_gmail_address: str = ""
    email_triage_max_fetch: int = Field(default=15, ge=1, le=50)
    # Phase 6: Tailscale Peer Sync (Disabled by Default)
    peer_sync_enabled: bool = False
    peer_sync_bind_host: str = "127.0.0.1"
    peer_sync_port: int = Field(default=8770, ge=1024, le=65535)
    peer_sync_target_url: str = ""
    peer_sync_node_name: str = ""
    peer_sync_allowed_peers: list[str] = Field(default_factory=list)

    @field_validator("default_gemini_model")
    @classmethod
    def _validate_gemini_model(cls, value: str) -> str:
        cleaned = value.strip()
        if cleaned not in GEMINI_MODELS:
            raise ValueError(f"Unsupported Gemini model: {cleaned!r}")
        return cleaned

    @field_validator("lm_studio_base_url")
    @classmethod
    def _validate_lm_url(cls, value: str) -> str:
        return validate_loopback_url(value, allow_path=False)

    @field_validator("temu_borg_base_url")
    @classmethod
    def _validate_temu_url(cls, value: str) -> str:
        return validate_temu_borg_url(value)

    @field_validator("kayock_voice_base_url")
    @classmethod
    def _validate_kayock_url(cls, value: str) -> str:
        return validate_kayock_voice_url(value)

    @field_validator("kayock_voice_default_voice")
    @classmethod
    def _validate_kayock_voice_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not VOICE_ID_RE.fullmatch(cleaned):
            raise ValueError("Invalid kayock_voice_default_voice identifier")
        return cleaned

    @field_validator("kayock_voice_output_device")
    @classmethod
    def _validate_kayock_output_device(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 64:
            raise ValueError("kayock_voice_output_device identifier exceeds 64 characters")
        return cleaned

    @field_validator("disabled_adapters")
    @classmethod
    def _validate_disabled_adapters(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        allowed = set(AVAILABLE_ADAPTERS)
        for item in value:
            norm = str(item).strip().lower()
            if norm not in allowed:
                raise ValueError(f"Unknown adapter ID: {item!r}")
            if norm not in seen:
                seen.append(norm)
        return sorted(seen)

    @field_validator("whisper_model")
    @classmethod
    def _validate_whisper_model(cls, value: str) -> str:
        cleaned = value.strip()
        if ".." in cleaned or not WHISPER_MODEL_RE.fullmatch(cleaned):
            raise ValueError("Invalid whisper_model identifier")
        return cleaned

    @field_validator("stt_hotkey")
    @classmethod
    def _validate_stt_hotkey(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 32:
            raise ValueError("stt_hotkey must be 1..32 characters")
        return cleaned

    @field_validator("voice_input_device")
    @classmethod
    def _validate_voice_device(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 64:
            raise ValueError("voice_input_device identifier exceeds 64 characters")
        return cleaned

    @field_validator("quick_summon_hotkey", "snap_to_chat_hotkey")
    @classmethod
    def _validate_quick_summon_hotkey(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 32:
            raise ValueError("Hotkey must be 1..32 characters")
        return cleaned

    @field_validator("vault_embedding_model")
    @classmethod
    def _validate_vault_embedding_model(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) > 96 or any(ch.isspace() for ch in cleaned):
            raise ValueError("Invalid vault_embedding_model identifier")
        return cleaned

    @field_validator("routing_fallback_chain")
    @classmethod
    def _validate_fallback_chain(
        cls, value: list[Literal["temu-borg", "lm-studio", "gemini"]]
    ) -> list[Literal["temu-borg", "lm-studio", "gemini"]]:
        seen: list[Literal["temu-borg", "lm-studio", "gemini"]] = []
        for item in value:
            if item not in seen:
                seen.append(item)
        return seen or ["temu-borg", "lm-studio", "gemini"]

    @field_validator("email_imap_host")
    @classmethod
    def _validate_email_imap_host(cls, value: str) -> str:
        cleaned = str(value or "").strip().lower()
        if not cleaned:
            return ""
        return validate_imap_host(cleaned)

    @field_validator("email_imap_username", "email_gmail_address")
    @classmethod
    def _validate_email_address(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if len(cleaned) > 160 or any(ch.isspace() for ch in cleaned):
            raise ValueError("Invalid email username/address")
        return cleaned

    @field_validator("peer_sync_bind_host")
    @classmethod
    def _validate_peer_bind(cls, value: str) -> str:
        return validate_tailscale_bind_host(value)

    @field_validator("peer_sync_target_url")
    @classmethod
    def _validate_peer_url(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not cleaned:
            return ""
        return validate_tailscale_peer_url(cleaned)

    @field_validator("peer_sync_node_name")
    @classmethod
    def _validate_peer_node_name(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if len(cleaned) > 64:
            raise ValueError("peer_sync_node_name exceeds 64 characters")
        return cleaned

    @field_validator("peer_sync_allowed_peers")
    @classmethod
    def _validate_peer_allowlist(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for item in value:
            host = validate_tailscale_bind_host(str(item or ""))
            if host not in out:
                out.append(host)
        if len(out) > 32:
            raise ValueError("peer_sync_allowed_peers exceeds 32 entries")
        return out

    @field_validator("alert_quiet_start", "alert_quiet_end", "daily_briefing_time")
    @classmethod
    def _validate_hhmm(cls, value: str) -> str:
        cleaned = value.strip()
        if not HHMM_RE.fullmatch(cleaned):
            raise ValueError("Time field must use 24h HH:MM format")
        return cleaned

    @model_validator(mode="after")
    def _reject_secrets(self) -> UserSettings:
        for field_name in (
            "default_gemini_model",
            "lm_studio_base_url",
            "temu_borg_base_url",
            "kayock_voice_base_url",
            "kayock_voice_default_voice",
            "kayock_voice_output_device",
            "voice_input_device",
            "whisper_model",
            "stt_hotkey",
            "quick_summon_hotkey",
            "snap_to_chat_hotkey",
            "email_imap_username",
            "email_gmail_address",
            "peer_sync_target_url",
            "peer_sync_node_name",
        ):
            val = getattr(self, field_name)
            if isinstance(val, str) and contains_secret_like_material(val):
                raise ValueError(f"Secret-like content prohibited in settings field {field_name}")
        return self


class SettingsStore:
    """Thread-safe persistent store for validated non-secret user settings."""

    def __init__(self, settings_path: Path) -> None:
        self.path = Path(settings_path)
        self._lock = threading.Lock()

    def load(self) -> UserSettings:
        """Load persisted settings, falling back to defaults when absent."""
        with self._lock:
            if not self.path.is_file():
                return UserSettings()
            if self.path.stat().st_size > MAX_SETTINGS_BYTES:
                raise PolicyViolationError("Settings file exceeds maximum size")
            raw_text = self.path.read_text(encoding="utf-8")
        try:
            parsed = json.loads(raw_text)
            if not isinstance(parsed, dict):
                raise PolicyViolationError("Settings file must be a JSON object")
            return UserSettings.model_validate(parsed)
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            raise PolicyViolationError(f"Invalid settings configuration: {exc}") from exc

    def save(self, patch: dict[str, Any]) -> UserSettings:
        """Validate a partial or full settings update and persist with 0600 permissions."""
        if not isinstance(patch, dict):
            raise PolicyViolationError("Settings update must be a JSON object")
        with self._lock:
            if self.path.is_file() and self.path.stat().st_size <= MAX_SETTINGS_BYTES:
                try:
                    existing_raw = json.loads(self.path.read_text(encoding="utf-8"))
                    current = (
                        UserSettings.model_validate(existing_raw)
                        if isinstance(existing_raw, dict)
                        else UserSettings()
                    )
                except (json.JSONDecodeError, ValidationError, ValueError):
                    current = UserSettings()
            else:
                current = UserSettings()
            merged = {**current.model_dump(), **patch}
            try:
                validated = UserSettings.model_validate(merged)
            except (ValidationError, ValueError) as exc:
                raise PolicyViolationError(f"Invalid settings value: {exc}") from exc
            _atomic_write_json(self.path, validated.model_dump())
            return validated

    def apply_to_config(
        self, base_config: BridgeConfig, settings: UserSettings | None = None
    ) -> BridgeConfig:
        """Overlay validated user settings onto a BridgeConfig instance."""
        resolved = settings if settings is not None else self.load()
        return replace(
            base_config,
            lm_studio_base_url=resolved.lm_studio_base_url,
            temu_borg_base_url=resolved.temu_borg_base_url,
            whisper_model=resolved.whisper_model,
            approval_ttl_seconds=resolved.approval_ttl_seconds,
            audit_retention_days=resolved.audit_retention_days,
            require_tts_preview=resolved.require_tts_preview,
            voice_input_device=resolved.voice_input_device,
            tts_engine=resolved.tts_engine,
            kayock_voice_enabled=resolved.kayock_voice_enabled,
            kayock_voice_mode=resolved.kayock_voice_mode,
            kayock_voice_base_url=resolved.kayock_voice_base_url,
            kayock_voice_default_voice=resolved.kayock_voice_default_voice,
            kayock_voice_speed=resolved.kayock_voice_speed,
            kayock_voice_volume=resolved.kayock_voice_volume,
            kayock_voice_output_device=resolved.kayock_voice_output_device,
            kayock_voice_auto_speak=resolved.kayock_voice_auto_speak,
            kayock_voice_rvc_memory_safe=resolved.kayock_voice_rvc_memory_safe,
        )


def save_allowlist_services_and_nodes(
    allowlist_path: Path, payload: dict[str, Any]
) -> HomelabAllowlistConfig:
    """Validate and save allowlisted services and nodes while preserving existing scripts."""
    if not isinstance(payload, dict):
        raise PolicyViolationError("Allowlist payload must be a JSON object")
    if set(payload.keys()) - {"services", "nodes"}:
        raise PolicyViolationError(
            "Only 'services' and 'nodes' may be updated from the desktop allowlist manager"
        )
    preserved_scripts: dict[str, Any] = {}
    if allowlist_path.is_file():
        try:
            existing = json.loads(allowlist_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("maintenance_scripts"), dict):
                preserved_scripts = dict(existing["maintenance_scripts"])
        except (OSError, json.JSONDecodeError):
            preserved_scripts = {}
    candidate = {
        "services": payload.get("services", {}),
        "nodes": payload.get("nodes", {}),
        "maintenance_scripts": preserved_scripts,
    }
    try:
        validated = HomelabAllowlistConfig.model_validate(candidate)
    except (ValidationError, ValueError) as exc:
        raise PolicyViolationError(f"Invalid homelab allowlist: {exc}") from exc
    _atomic_write_json(allowlist_path, validated.model_dump(mode="json"))
    return validated
