"""Server-side policy enforcement: allowlists, URL/ID validation, bounds, and HTTP safety."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

DEFAULT_LM_STUDIO_URL = "http://127.0.0.1:1234"
DEFAULT_TEMU_BORG_URL = "http://127.0.0.1:8080"
DEFAULT_KAYOCK_VOICE_URL = "http://127.0.0.1:8768"
DEFAULT_KAYOCK_NATIVE_URL = "https://127.0.0.1:8766"
DEFAULT_TIMEOUT_SECONDS = 3.0
DEFAULT_MAX_BYTES = 512 * 1024  # 512 KiB
MAX_ALLOWED_BYTES = 2 * 1024 * 1024  # 2 MiB
MIN_ALLOWED_BYTES = 256

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
TAILSCALE_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
PRIVATE_HOSTNAME_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,252}$")
SERVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DISALLOWED_SUBSTRINGS = ("://", "/", "\\", "..", ";", "|", "&", "$", "`", "\n", "\r", "\x00")


class PolicyViolationError(ValueError):
    """Raised when an input violates server-side security policy."""


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(UTC).isoformat()


def validate_service_id(service_id: Any) -> str:
    """Strictly validate service_id against allowlist identifier rules."""
    if not isinstance(service_id, str):
        raise PolicyViolationError("service_id must be a string")
    candidate = service_id.strip()
    if not candidate:
        raise PolicyViolationError("service_id must not be empty")
    for bad in DISALLOWED_SUBSTRINGS:
        if bad in candidate:
            raise PolicyViolationError("service_id contains prohibited characters")
    if not SERVICE_ID_RE.fullmatch(candidate):
        raise PolicyViolationError(
            "service_id must match ^[a-z0-9][a-z0-9_-]{0,63}$"
        )
    return candidate


def validate_loopback_url(url: str, *, allow_path: bool = False) -> str:
    """Ensure endpoint URL uses http(s) and points strictly to loopback."""
    if not isinstance(url, str) or not url.strip():
        raise PolicyViolationError("Endpoint URL must be a non-empty string")
    parsed = urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise PolicyViolationError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise PolicyViolationError("URLs must not embed credentials")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise PolicyViolationError(
            f"Non-loopback host {host!r} is prohibited by server policy"
        )
    if ".." in parsed.path.split("/"):
        raise PolicyViolationError("Endpoint URL path must not contain '..' segments")
    if not allow_path and parsed.path not in {"", "/"}:
        raise PolicyViolationError("Base endpoint URL must not include a path prefix")
    if parsed.query or parsed.fragment:
        raise PolicyViolationError("Base endpoint URL must not include query or fragment")
    return url.strip().rstrip("/")


def _validate_private_url(
    url: str, *, allow_path: bool, label: str
) -> str:
    """Validate a loopback, RFC1918, Tailscale CGNAT, or .ts.net/.local HTTP(S) URL."""
    if not isinstance(url, str) or not url.strip():
        raise PolicyViolationError(f"{label} must be a non-empty string")
    parsed = urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise PolicyViolationError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise PolicyViolationError("URLs must not embed credentials")
    if ".." in parsed.path.split("/"):
        raise PolicyViolationError("Endpoint URL path must not contain '..' segments")
    if not allow_path and parsed.path not in {"", "/"}:
        raise PolicyViolationError("Base endpoint URL must not include a path prefix")
    if parsed.query or parsed.fragment:
        raise PolicyViolationError(f"{label} must not include query or fragment")

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise PolicyViolationError(f"{label} must specify a host")
    if host in LOOPBACK_HOSTS:
        return url.strip().rstrip("/")

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        if PRIVATE_HOSTNAME_RE.fullmatch(host) and (
            host.endswith(".ts.net") or host.endswith(".local")
        ):
            return url.strip().rstrip("/")
        raise PolicyViolationError(
            f"Host {host!r} is not an allowed loopback, LAN, or Tailscale target"
        ) from None

    if ip_obj.is_unspecified or ip_obj.is_link_local or ip_obj.is_multicast:
        raise PolicyViolationError(f"Unsafe IP target {host!r} is prohibited")
    if ip_obj.is_loopback or ip_obj.is_private or ip_obj in TAILSCALE_CGNAT_NET:
        return url.strip().rstrip("/")
    raise PolicyViolationError(f"Public IP target {host!r} is prohibited by homelab policy")


def validate_homelab_health_url(url: str) -> str:
    """Validate an allowlisted homelab health URL (loopback, RFC1918, CGNAT, or .ts.net/.local)."""
    return _validate_private_url(url, allow_path=True, label="Homelab health URL")


def validate_temu_borg_url(url: str) -> str:
    """Validate a Temu Borg base URL (loopback, RFC1918, CGNAT, or .ts.net/.local, no path)."""
    return _validate_private_url(url, allow_path=False, label="Temu Borg URL")


def validate_kayock_voice_url(url: str) -> str:
    """Validate a Kayock Voice base URL (loopback, RFC1918, CGNAT, or .ts.net/.local, no path)."""
    return _validate_private_url(url, allow_path=False, label="Kayock Voice URL")


def validate_calendar_sync_url(url: str) -> str:
    """Validate an optional read-only calendar sync URL (HTTPS, or HTTP on loopback only)."""
    if not isinstance(url, str) or not url.strip():
        raise PolicyViolationError("Calendar sync URL must be a non-empty string")
    parsed = urlsplit(url.strip())
    if parsed.username or parsed.password:
        raise PolicyViolationError("Calendar sync URL must not embed credentials")
    if ".." in parsed.path.split("/"):
        raise PolicyViolationError("Calendar sync URL path must not contain '..' segments")
    if parsed.fragment:
        raise PolicyViolationError("Calendar sync URL must not include fragments")
    host = (parsed.hostname or "").lower()
    if not host:
        raise PolicyViolationError("Calendar sync URL must include a host")
    try:
        ip_obj = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip_obj = None
    if ip_obj is not None and (
        ip_obj.is_unspecified or ip_obj.is_link_local or ip_obj.is_multicast
    ):
        raise PolicyViolationError(
            f"Calendar sync URL IP target {host!r} is prohibited by policy"
        )
    if parsed.scheme == "https":
        return url.strip()
    if parsed.scheme == "http" and host in LOOPBACK_HOSTS:
        return url.strip()
    raise PolicyViolationError("Calendar sync URL must use https (or http on loopback)")


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    norm = raw.strip().lower()
    if norm in {"1", "true", "yes", "on"}:
        return True
    if norm in {"0", "false", "no", "off"}:
        return False
    raise PolicyViolationError(f"Invalid boolean value for {name}: {raw!r}")


@dataclass(frozen=True)
class ServiceSpec:
    """Allowlisted local service metadata."""

    service_id: str
    owner: str
    permission_scope: str
    health_path: str
    models_path: str


ALLOWLISTED_SERVICES: dict[str, ServiceSpec] = {
    "lm-studio": ServiceSpec(
        service_id="lm-studio",
        owner="local-inference",
        permission_scope="read-only:health,models",
        health_path="/v1/models",
        models_path="/api/v0/models",
    ),
    "homelab": ServiceSpec(
        service_id="homelab",
        owner="local-homelab",
        permission_scope="read-only:telemetry,services,nodes",
        health_path="",
        models_path="",
    ),
    "calendar-tasks": ServiceSpec(
        service_id="calendar-tasks",
        owner="personal-schedule",
        permission_scope="read-only:events,tasks,briefing",
        health_path="",
        models_path="",
    ),
    "voice": ServiceSpec(
        service_id="voice",
        owner="local-voice",
        permission_scope="read-only:capabilities,tts-preview",
        health_path="",
        models_path="",
    ),
    "temu-borg": ServiceSpec(
        service_id="temu-borg",
        owner="local-swarm",
        permission_scope="read-only:health,identity,models,orchestrator",
        health_path="/health",
        models_path="/v1/models",
    ),
    "kayock-voice": ServiceSpec(
        service_id="kayock-voice",
        owner="local-voice-engine",
        permission_scope="read-only:health,voices",
        health_path="/health",
        models_path="/v1/voices",
    ),
    "email-triage": ServiceSpec(
        service_id="email-triage",
        owner="personal-mail",
        permission_scope="read-only:search,unread,thread;controlled-action:email_create_draft",
        health_path="",
        models_path="",
    ),
}


@dataclass(frozen=True)
class BridgeConfig:
    """Validated runtime configuration for tim-mcp-bridge."""

    mode: str = "live"
    read_only_mode: bool = True
    actions_enabled: bool = False
    kill_switch: bool = False
    lm_studio_base_url: str = DEFAULT_LM_STUDIO_URL
    temu_borg_base_url: str = DEFAULT_TEMU_BORG_URL
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_bytes: int = DEFAULT_MAX_BYTES
    memory_db_path: Path = Path("data/memory.db")
    audit_log_path: Path | None = None
    homelab_config_path: Path | None = None
    calendar_db_path: Path | None = None
    calendar_sync_enabled: bool = False
    calendar_sync_provider: str = "none"
    calendar_sync_url: str | None = None
    whisper_model: str = "base.en"
    whisper_device: str = "auto"
    piper_model_path: Path | None = None
    voice_max_seconds: int = 30
    approval_ttl_seconds: int = 120
    audit_retention_days: int = 30
    require_tts_preview: bool = True
    voice_input_device: str | None = None
    tts_engine: str = "auto"
    kayock_voice_enabled: bool = True
    kayock_voice_mode: str = "openai_adapter"
    kayock_voice_base_url: str = DEFAULT_KAYOCK_VOICE_URL
    kayock_voice_default_voice: str = "father_fox"
    kayock_voice_speed: float = 1.0
    kayock_voice_volume: float = 1.0
    kayock_voice_output_device: str | None = None
    kayock_voice_auto_speak: bool = False
    kayock_voice_rvc_memory_safe: bool = True

    def __post_init__(self) -> None:
        if self.mode not in {"live", "simulated"}:
            raise PolicyViolationError(f"Invalid bridge mode: {self.mode!r}")
        object.__setattr__(
            self,
            "lm_studio_base_url",
            validate_loopback_url(self.lm_studio_base_url, allow_path=False),
        )
        object.__setattr__(
            self,
            "temu_borg_base_url",
            validate_temu_borg_url(self.temu_borg_base_url),
        )
        if not (0.1 <= self.timeout_seconds <= 30.0):
            raise PolicyViolationError("timeout_seconds must be between 0.1 and 30.0")
        if not (MIN_ALLOWED_BYTES <= self.max_bytes <= MAX_ALLOWED_BYTES):
            raise PolicyViolationError(
                f"max_bytes must be between {MIN_ALLOWED_BYTES} and {MAX_ALLOWED_BYTES}"
            )
        norm_provider = (self.calendar_sync_provider or "none").strip().lower()
        if norm_provider not in {"none", "google", "caldav"}:
            raise PolicyViolationError(
                f"Invalid calendar_sync_provider: {self.calendar_sync_provider!r}"
            )
        object.__setattr__(self, "calendar_sync_provider", norm_provider)
        if self.calendar_sync_url is not None and self.calendar_sync_url.strip():
            object.__setattr__(
                self,
                "calendar_sync_url",
                validate_calendar_sync_url(self.calendar_sync_url),
            )
        else:
            object.__setattr__(self, "calendar_sync_url", None)

        w_dev = (self.whisper_device or "auto").strip().lower()
        if w_dev not in {"auto", "cpu", "cuda"}:
            raise PolicyViolationError(f"Invalid whisper_device: {self.whisper_device!r}")
        object.__setattr__(self, "whisper_device", w_dev)
        if not (3 <= int(self.voice_max_seconds) <= 30):
            raise PolicyViolationError("voice_max_seconds must be between 3 and 30")
        if not (30 <= int(self.approval_ttl_seconds) <= 600):
            raise PolicyViolationError("approval_ttl_seconds must be between 30 and 600")
        if not (1 <= int(self.audit_retention_days) <= 365):
            raise PolicyViolationError("audit_retention_days must be between 1 and 365")
        tts_eng = (self.tts_engine or "auto").strip().lower()
        if tts_eng not in {"auto", "kayock-voice", "piper", "spd-say"}:
            raise PolicyViolationError(f"Invalid tts_engine: {self.tts_engine!r}")
        object.__setattr__(self, "tts_engine", tts_eng)

        kv_mode = (self.kayock_voice_mode or "openai_adapter").strip().lower()
        if kv_mode not in {"openai_adapter", "native"}:
            raise PolicyViolationError(f"Invalid kayock_voice_mode: {self.kayock_voice_mode!r}")
        object.__setattr__(self, "kayock_voice_mode", kv_mode)
        object.__setattr__(
            self,
            "kayock_voice_base_url",
            validate_kayock_voice_url(self.kayock_voice_base_url),
        )
        kv_voice = (self.kayock_voice_default_voice or "father_fox").strip()
        if not re.fullmatch(r"^[a-zA-Z0-9._-]{1,64}$", kv_voice):
            raise PolicyViolationError("Invalid kayock_voice_default_voice identifier")
        object.__setattr__(self, "kayock_voice_default_voice", kv_voice)
        if not (0.5 <= float(self.kayock_voice_speed) <= 2.0):
            raise PolicyViolationError("kayock_voice_speed must be between 0.5 and 2.0")
        if not (0.0 <= float(self.kayock_voice_volume) <= 1.0):
            raise PolicyViolationError("kayock_voice_volume must be between 0.0 and 1.0")

    def resolved_calendar_db_path(self) -> Path:
        """Return explicit calendar_db_path or sibling calendar_tasks.db next to memory.db."""
        if self.calendar_db_path is not None:
            return Path(self.calendar_db_path)
        return Path(self.memory_db_path).parent / "calendar_tasks.db"

    @classmethod
    def from_env(cls, repo_root: Path | None = None) -> BridgeConfig:
        """Build a validated BridgeConfig from environment variables."""
        if repo_root is not None:
            data_root = repo_root / "data"
        else:
            candidate_root = Path(__file__).resolve().parents[2]
            if (candidate_root / "pyproject.toml").is_file():
                data_root = candidate_root / "data"
            else:
                xdg_data = os.environ.get("XDG_DATA_HOME")
                base_data = (
                    Path(xdg_data).expanduser()
                    if xdg_data
                    else (Path.home() / ".local" / "share")
                )
                data_root = base_data / "tim-mcp-bridge"

        mode = os.environ.get("BRIDGE_MODE", "live").strip().lower()
        read_only_mode = _parse_bool_env("BRIDGE_READ_ONLY", True)
        actions_enabled = _parse_bool_env("BRIDGE_ACTIONS_ENABLED", False)
        kill_switch = _parse_bool_env("BRIDGE_KILL_SWITCH", False)
        lm_url = os.environ.get("LM_STUDIO_ENDPOINT", DEFAULT_LM_STUDIO_URL)
        temu_url = os.environ.get("TEMU_BORG_ENDPOINT", DEFAULT_TEMU_BORG_URL)
        timeout = float(os.environ.get("BRIDGE_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS))
        max_bytes = int(os.environ.get("BRIDGE_MAX_BYTES", DEFAULT_MAX_BYTES))
        db_raw = os.environ.get("BRIDGE_MEMORY_DB")
        db_path = Path(db_raw).expanduser() if db_raw else (data_root / "memory.db")
        audit_raw = os.environ.get("BRIDGE_AUDIT_LOG")
        audit_log_path = (
            Path(audit_raw).expanduser() if audit_raw else (db_path.parent / "audit.jsonl")
        )
        homelab_raw = os.environ.get("BRIDGE_HOMELAB_CONFIG")
        homelab_config_path = (
            Path(homelab_raw).expanduser() if homelab_raw and homelab_raw.strip() else None
        )
        cal_db_raw = os.environ.get("BRIDGE_CALENDAR_DB")
        cal_db_path = (
            Path(cal_db_raw).expanduser() if cal_db_raw and cal_db_raw.strip() else None
        )
        cal_sync_enabled = _parse_bool_env("BRIDGE_CALENDAR_SYNC_ENABLED", False)
        cal_sync_provider = os.environ.get("BRIDGE_CALENDAR_SYNC_PROVIDER", "none")
        cal_sync_url = os.environ.get("BRIDGE_CALENDAR_SYNC_URL")
        whisper_model = os.environ.get("BRIDGE_WHISPER_MODEL", "base.en").strip() or "base.en"
        whisper_device = os.environ.get("BRIDGE_WHISPER_DEVICE", "auto").strip() or "auto"
        piper_raw = os.environ.get("BRIDGE_PIPER_MODEL")
        piper_model_path = (
            Path(piper_raw).expanduser() if piper_raw and piper_raw.strip() else None
        )
        voice_max_seconds = int(os.environ.get("BRIDGE_VOICE_MAX_SECONDS", 30))
        kayock_enabled = _parse_bool_env("KAYOCK_VOICE_ENABLED", True)
        kayock_mode = os.environ.get("KAYOCK_VOICE_MODE", "openai_adapter").strip().lower()
        kayock_url = os.environ.get("KAYOCK_VOICE_ENDPOINT", DEFAULT_KAYOCK_VOICE_URL)
        return cls(
            mode=mode,
            read_only_mode=read_only_mode,
            actions_enabled=actions_enabled,
            kill_switch=kill_switch,
            lm_studio_base_url=lm_url,
            temu_borg_base_url=temu_url,
            timeout_seconds=timeout,
            max_bytes=max_bytes,
            memory_db_path=db_path,
            audit_log_path=audit_log_path,
            homelab_config_path=homelab_config_path,
            calendar_db_path=cal_db_path,
            calendar_sync_enabled=cal_sync_enabled,
            calendar_sync_provider=cal_sync_provider,
            calendar_sync_url=cal_sync_url,
            whisper_model=whisper_model,
            whisper_device=whisper_device,
            piper_model_path=piper_model_path,
            voice_max_seconds=voice_max_seconds,
            kayock_voice_enabled=kayock_enabled,
            kayock_voice_mode=kayock_mode,
            kayock_voice_base_url=kayock_url,
        )


class RuntimeSafetyState:
    """Thread-safe runtime safety flags for operator read-only, actions, and kill-switch."""

    def __init__(self, base_config: BridgeConfig) -> None:
        self._lock = threading.Lock()
        self._read_only_mode = bool(base_config.read_only_mode)
        self._actions_enabled = bool(base_config.actions_enabled)
        self._kill_switch = bool(base_config.kill_switch)

    def snapshot(self) -> dict[str, bool]:
        """Return a copy of the current runtime safety flags."""
        with self._lock:
            return {
                "read_only_mode": self._read_only_mode,
                "actions_enabled": self._actions_enabled,
                "kill_switch": self._kill_switch,
            }

    def apply_to(self, config: BridgeConfig) -> BridgeConfig:
        """Return a BridgeConfig copy with current runtime safety flags applied."""
        with self._lock:
            return replace(
                config,
                read_only_mode=self._read_only_mode,
                actions_enabled=self._actions_enabled,
                kill_switch=self._kill_switch,
            )

    def update(
        self,
        *,
        read_only_mode: bool | None = None,
        actions_enabled: bool | None = None,
        kill_switch: bool | None = None,
        actor: str = "operator",
    ) -> dict[str, bool]:
        """Validate actor and update runtime safety flags with audit logging."""
        if not isinstance(actor, str) or not actor.strip():
            raise PolicyViolationError("actor is required to update safety state")
        cleaned_actor = actor.strip()[:64]
        for name, val in (
            ("read_only_mode", read_only_mode),
            ("actions_enabled", actions_enabled),
            ("kill_switch", kill_switch),
        ):
            if val is not None and not isinstance(val, bool):
                raise PolicyViolationError(f"{name} must be a boolean")

        with self._lock:
            if read_only_mode is not None:
                self._read_only_mode = read_only_mode
            if actions_enabled is not None:
                self._actions_enabled = actions_enabled
            if kill_switch is not None:
                self._kill_switch = kill_switch
            state = {
                "read_only_mode": self._read_only_mode,
                "actions_enabled": self._actions_enabled,
                "kill_switch": self._kill_switch,
            }

        from bridge.audit import get_audit_logger

        get_audit_logger().record(
            "safety.state.update",
            outcome="updated",
            actor=cleaned_actor,
            details=state,
        )
        return state


@dataclass(frozen=True)
class BoundedHttpResult:
    """Result of a bounded loopback HTTP GET JSON request."""

    status: str  # healthy | unauthorized | unreachable | malformed
    http_status: int | None
    latency_ms: float
    payload: dict[str, Any] | None
    error: str | None


async def _bounded_http_get_json_validated(
    url: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_BYTES,
    headers: dict[str, str] | None = None,
    client_factory: Any = None,
) -> BoundedHttpResult:
    """Perform a pre-validated HTTP GET expecting a bounded JSON object."""
    started = time.monotonic()
    try:
        async with (
            client_factory()
            if client_factory is not None
            else httpx.AsyncClient(
                timeout=httpx.Timeout(timeout_seconds),
                follow_redirects=False,
                trust_env=False,
            )
        ) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                latency_ms = round((time.monotonic() - started) * 1000.0, 2)
                if 300 <= resp.status_code < 400:
                    return BoundedHttpResult(
                        status="malformed",
                        http_status=resp.status_code,
                        latency_ms=latency_ms,
                        payload=None,
                        error=f"HTTP redirects are disallowed (HTTP {resp.status_code})",
                    )
                if resp.status_code in {401, 403}:
                    return BoundedHttpResult(
                        status="unauthorized",
                        http_status=resp.status_code,
                        latency_ms=latency_ms,
                        payload=None,
                        error=f"Unauthorized response (HTTP {resp.status_code})",
                    )
                if resp.status_code != 200:
                    return BoundedHttpResult(
                        status="unreachable",
                        http_status=resp.status_code,
                        latency_ms=latency_ms,
                        payload=None,
                        error=f"Unexpected HTTP status {resp.status_code}",
                    )

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes(chunk_size=16384):
                    total += len(chunk)
                    if total > max_bytes:
                        return BoundedHttpResult(
                            status="malformed",
                            http_status=resp.status_code,
                            latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                            payload=None,
                            error=f"Response exceeded max_bytes limit ({max_bytes} bytes)",
                        )
                    chunks.append(chunk)

                raw = b"".join(chunks)
                try:
                    decoded = raw.decode("utf-8")
                    data = json.loads(decoded)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    return BoundedHttpResult(
                        status="malformed",
                        http_status=resp.status_code,
                        latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                        payload=None,
                        error=f"Malformed JSON payload: {exc}",
                    )

                if not isinstance(data, dict):
                    return BoundedHttpResult(
                        status="malformed",
                        http_status=resp.status_code,
                        latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                        payload=None,
                        error="Expected top-level JSON object",
                    )

                return BoundedHttpResult(
                    status="healthy",
                    http_status=resp.status_code,
                    latency_ms=round((time.monotonic() - started) * 1000.0, 2),
                    payload=data,
                    error=None,
                )
    except httpx.TimeoutException:
        return BoundedHttpResult(
            status="unreachable",
            http_status=None,
            latency_ms=round((time.monotonic() - started) * 1000.0, 2),
            payload=None,
            error=f"Request timed out after {timeout_seconds}s",
        )
    except (httpx.RequestError, OSError) as exc:
        return BoundedHttpResult(
            status="unreachable",
            http_status=None,
            latency_ms=round((time.monotonic() - started) * 1000.0, 2),
            payload=None,
            error=f"Connection failed: {type(exc).__name__}",
        )


async def bounded_http_get_json(
    url: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> BoundedHttpResult:
    """Perform a loopback-only HTTP GET expecting a bounded JSON object."""
    validated = validate_loopback_url(url, allow_path=True)
    return await _bounded_http_get_json_validated(
        validated, timeout_seconds=timeout_seconds, max_bytes=max_bytes
    )


async def bounded_private_http_get_json(
    url: str,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = 64 * 1024,
    headers: dict[str, str] | None = None,
    client_factory: Any = None,
) -> BoundedHttpResult:
    """Perform a homelab private/loopback/Tailscale HTTP GET expecting a bounded JSON object."""
    validated = validate_homelab_health_url(url)
    return await _bounded_http_get_json_validated(
        validated,
        timeout_seconds=timeout_seconds,
        max_bytes=max_bytes,
        headers=headers,
        client_factory=client_factory,
    )


MCP_SERVER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
VAULT_NAMESPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_DISALLOWED_MCP_SHELLS = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "fish",
        "csh",
        "tcsh",
        "ksh",
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
    }
)
_BLOCKED_VAULT_SYSTEM_PREFIXES = (
    "/etc",
    "/proc",
    "/sys",
    "/dev",
    "/boot",
    "/root",
    "/var",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
)
_BLOCKED_VAULT_SEGMENT_NAMES = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".aws",
        ".kube",
        ".docker",
        ".pki",
        ".mozilla",
        ".thunderbird",
        ".1password",
    }
)
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)*"
    r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$"
)


def _is_loopback_private_or_tailscale_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    if ip_obj.is_unspecified or ip_obj.is_multicast or ip_obj.is_link_local:
        return False
    if ip_obj.is_loopback:
        return True
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in TAILSCALE_CGNAT_NET:
        return True
    if ip_obj.is_private:
        return True
    return False


def validate_mcp_server_id(server_id: str) -> str:
    """Validate an external MCP server identifier."""
    candidate = str(server_id or "").strip()
    if not MCP_SERVER_ID_RE.fullmatch(candidate):
        raise PolicyViolationError(
            "Invalid mcp server_id (expected lowercase alphanumeric, '-' or '_', 1-32 chars)"
        )
    return candidate


def validate_vault_namespace(namespace: str) -> str:
    """Validate a local knowledge vault collection namespace."""
    candidate = str(namespace or "").strip()
    if not VAULT_NAMESPACE_RE.fullmatch(candidate):
        raise PolicyViolationError(
            "Invalid vault namespace (expected lowercase alphanumeric, '-' or '_', 1-32 chars)"
        )
    return candidate


def validate_mcp_stdio_command(
    command: str, args: list[str] | tuple[str, ...] | None = None
) -> tuple[str, list[str]]:
    """Validate an external MCP stdio executable and argv without allowing shells."""
    cmd = str(command or "").strip()
    if not cmd or len(cmd) > 512 or "\x00" in cmd or "\n" in cmd or "\r" in cmd:
        raise PolicyViolationError("Invalid MCP stdio command")
    if Path(cmd).parts and ".." in Path(cmd).parts:
        raise PolicyViolationError("MCP stdio command cannot contain '..' segments")
    exe_name = Path(cmd).name.lower()
    if exe_name in _DISALLOWED_MCP_SHELLS:
        raise PolicyViolationError(
            f"MCP stdio command '{exe_name}' is blocked; configure the target binary directly"
        )
    raw_args = list(args or ())
    if len(raw_args) > 64:
        raise PolicyViolationError("MCP stdio args exceed maximum count of 64")
    clean_args: list[str] = []
    for item in raw_args:
        if not isinstance(item, str):
            raise PolicyViolationError("All MCP stdio args must be strings")
        if "\x00" in item or "\n" in item or "\r" in item or len(item) > 2048:
            raise PolicyViolationError("Invalid MCP stdio argument")
        clean_args.append(item)
    return cmd, clean_args


def validate_mcp_http_url(url: str) -> str:
    """Validate an external MCP Streamable HTTP endpoint URL."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 512 or any(ch.isspace() for ch in raw):
        raise PolicyViolationError("Invalid MCP HTTP URL")
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise PolicyViolationError("MCP URL scheme must be http or https")
    if parsed.username or parsed.password or parsed.fragment:
        raise PolicyViolationError("MCP URL must not contain userinfo or fragments")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise PolicyViolationError("MCP URL requires a hostname")
    if host in LOOPBACK_HOSTS:
        return parsed.geturl()
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        if not _HOSTNAME_RE.fullmatch(host):
            raise PolicyViolationError("MCP URL hostname is invalid")
        if scheme != "https":
            raise PolicyViolationError(
                "Plain HTTP MCP endpoints are restricted to loopback, RFC1918, or Tailscale CGNAT hosts"
            )
        return parsed.geturl()

    if ip_obj.is_unspecified or ip_obj.is_multicast or ip_obj.is_link_local:
        raise PolicyViolationError("MCP URL target IP is forbidden")
    if scheme == "http" and not _is_loopback_private_or_tailscale_ip(ip_obj):
        raise PolicyViolationError(
            "Plain HTTP MCP endpoints are restricted to loopback, RFC1918, or Tailscale CGNAT hosts"
        )
    return parsed.geturl()


def validate_vault_folder_path(raw_path: str | Path) -> Path:
    """Validate an explicitly selected local Knowledge Vault folder path."""
    text = str(raw_path or "").strip()
    if not text or "\x00" in text or "://" in text:
        raise PolicyViolationError("Invalid vault folder path")
    candidate = Path(text)
    if ".." in candidate.parts:
        raise PolicyViolationError("Vault folder path must not contain traversal segments ('..')")
    expanded = candidate.expanduser()
    if expanded.is_symlink():
        raise PolicyViolationError("Vault folder root must not be a symlink")
    resolved = expanded.resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise PolicyViolationError(f"Vault folder does not exist or is not a directory: {resolved}")
    posix = resolved.as_posix().rstrip("/") or "/"
    if posix == "/":
        raise PolicyViolationError("Filesystem root '/' cannot be indexed in Knowledge Vault")
    home_dir = Path.home().resolve()
    if resolved == home_dir:
        raise PolicyViolationError(
            "Home root cannot be indexed directly; select a dedicated subfolder"
        )
    for prefix in _BLOCKED_VAULT_SYSTEM_PREFIXES:
        if posix == prefix or posix.startswith(prefix + "/"):
            raise PolicyViolationError(f"System directory cannot be indexed: {posix}")
    for part in resolved.parts:
        if part in _BLOCKED_VAULT_SEGMENT_NAMES:
            raise PolicyViolationError(f"Sensitive credential directory cannot be indexed: {part}")
    if (home_dir / ".config").resolve() in (resolved, *resolved.parents):
        if resolved.name in {"gcloud", "gh", "op", "1Password"}:
            raise PolicyViolationError(f"Sensitive config directory cannot be indexed: {posix}")
    return resolved


def validate_imap_host(host: str) -> str:
    """Validate an IMAP hostname or IP while rejecting unspecified/link-local targets."""
    candidate = str(host or "").strip().lower()
    if (
        not candidate
        or len(candidate) > 253
        or any(ch.isspace() for ch in candidate)
        or "/" in candidate
        or ":" in candidate
    ):
        raise PolicyViolationError("Invalid IMAP hostname")
    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError:
        if not _HOSTNAME_RE.fullmatch(candidate):
            raise PolicyViolationError("Invalid IMAP hostname format")
        return candidate
    if ip_obj.is_unspecified or ip_obj.is_multicast or ip_obj.is_link_local:
        raise PolicyViolationError("Forbidden IMAP IP target")
    return candidate


def validate_tailscale_bind_host(host: str) -> str:
    """Validate peer sync bind host: strictly loopback, RFC1918, or Tailscale CGNAT."""
    candidate = str(host or "").strip().strip("[]").lower()
    if not candidate:
        raise PolicyViolationError("Peer sync bind host is required")
    if candidate == "localhost":
        return "127.0.0.1"
    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError as exc:
        raise PolicyViolationError(
            "Peer sync bind host must be a loopback, RFC1918, or Tailscale CGNAT IP"
        ) from exc
    if not _is_loopback_private_or_tailscale_ip(ip_obj):
        raise PolicyViolationError(
            "Peer sync bind host must be loopback, RFC1918, or within 100.64.0.0/10"
        )
    return str(ip_obj)


def validate_tailscale_peer_url(url: str) -> str:
    """Validate peer sync URL: strictly loopback, RFC1918, or Tailscale CGNAT 100.64.0.0/10."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 256 or any(ch.isspace() for ch in raw):
        raise PolicyViolationError("Invalid peer sync URL")
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise PolicyViolationError("Peer sync URL must use http or https")
    if parsed.username or parsed.password or parsed.fragment:
        raise PolicyViolationError("Peer sync URL cannot include userinfo or fragments")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise PolicyViolationError("Peer sync URL requires a host")
    if host not in LOOPBACK_HOSTS:
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError as exc:
            raise PolicyViolationError(
                "Peer sync host must be localhost, loopback, RFC1918, or Tailscale 100.64.0.0/10 IP"
            ) from exc
        if not _is_loopback_private_or_tailscale_ip(ip_obj):
            raise PolicyViolationError(
                "Peer sync host is outside loopback, RFC1918, and Tailscale 100.64.0.0/10"
            )
    return parsed.geturl()

