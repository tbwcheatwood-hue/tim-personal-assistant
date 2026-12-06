"""Voice domain validation and execution for controlled actions."""

from __future__ import annotations

import asyncio
import concurrent.futures
from collections.abc import Callable
from typing import Any

from bridge.policy import BridgeConfig, PolicyViolationError

VOICE_ACTIONS = frozenset({"voice_speak_text"})


def _load_voice_tts_module_or_deny(
    *, for_execution: bool, denied_exc_cls: type[Exception]
) -> Any:
    try:
        from bridge.voice import tts
    except ModuleNotFoundError as exc:
        err = "Voice TTS module is not installed"
        raise denied_exc_cls(err) if for_execution else PolicyViolationError(err) from exc
    return tts


def validate_voice_action(
    action_name: str,
    args: dict[str, Any],
    *,
    for_execution: bool,
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Validate and canonicalize voice action arguments."""
    if action_name != "voice_speak_text":
        raise PolicyViolationError(f"Unsupported voice action: {action_name!r}")
    tts_mod = _load_voice_tts_module_or_deny(
        for_execution=for_execution, denied_exc_cls=denied_exc_cls
    )
    unknown = set(args.keys()) - {"text", "voice", "speed"}
    if unknown:
        raise PolicyViolationError(f"Unsupported action arguments: {sorted(unknown)}")
    out_args: dict[str, Any] = {"text": tts_mod.validate_tts_text(args.get("text"))}
    if args.get("voice") is not None:
        from bridge.adapters.kayock_voice import validate_voice_id

        out_args["voice"] = validate_voice_id(str(args["voice"]))
    if args.get("speed") is not None:
        raw_speed = args["speed"]
        if isinstance(raw_speed, bool) or not isinstance(raw_speed, (int, float)):
            raise PolicyViolationError("speed must be a number between 0.5 and 2.0")
        sp = float(raw_speed)
        if not (0.5 <= sp <= 2.0):
            raise PolicyViolationError("speed must be between 0.5 and 2.0")
        out_args["speed"] = sp
    return out_args


def execute_voice_action(
    *,
    approval_id: str,
    action_name: str,
    validated_args: dict[str, Any],
    now_iso: str,
    idempotency_key: str,
    cfg: BridgeConfig,
    tts_runner: Callable[[str], dict[str, Any]] | None,
    denied_exc_cls: type[Exception],
) -> dict[str, Any]:
    """Execute a validated voice TTS playback action."""
    if action_name != "voice_speak_text":
        raise denied_exc_cls(f"Unsupported voice action: {action_name!r}")
    text = str(validated_args["text"])
    voice_arg = (
        str(validated_args["voice"]) if validated_args.get("voice") is not None else None
    )
    speed_arg = (
        float(validated_args["speed"]) if validated_args.get("speed") is not None else None
    )
    if tts_runner is not None and voice_arg is None and speed_arg is None:
        speech_res = tts_runner(text)
    else:
        tts_mod = _load_voice_tts_module_or_deny(
            for_execution=True, denied_exc_cls=denied_exc_cls
        )
        svc = tts_mod.TTSService(cfg)

        async def _speak() -> dict[str, Any]:
            return dict(
                await svc.speak_text(
                    text,
                    consent_granted=True,
                    muted=False,
                    voice=voice_arg,
                    speed=speed_arg,
                )
            )

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            speech_res = asyncio.run(_speak())
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                speech_res = pool.submit(asyncio.run, _speak()).result(timeout=35.0)
    return {
        "executed": True,
        "approval_id": approval_id,
        "action_name": action_name,
        "speech": speech_res,
        "executed_at": now_iso,
        "idempotency_key": idempotency_key,
        "idempotent_replay": False,
    }
