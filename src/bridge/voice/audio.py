"""Cross-platform audio capture, RMS VAD, WAV framing, and cancellable playback."""

from __future__ import annotations

import array
import asyncio
import importlib
import io
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import wave
from typing import Any

from bridge.policy import PolicyViolationError

_LOG = logging.getLogger(__name__)
SAMPLE_RATE = 16000
SAMPLE_WIDTH_BYTES = 2
MAX_AUDIO_BYTES = 5 * 1024 * 1024
DEFAULT_PLAYBACK_SAMPLE_RATE = 48000
DEFAULT_LEAD_IN_MS = 500
_SAFE_DEVICE_ID_RE = re.compile(r"^[a-zA-Z0-9._:@/-]{1,64}$")
_PIPEWIRE_SINK_RE = re.compile(r"^\s*(\*)?\s*(\d+)\.\s+(.+?)(?:\s+\[vol:[^\]]*\])?\s*$")


def _sanitize_device_target(device: str | None) -> str | None:
    if device is None:
        return None
    cleaned = str(device).strip()
    if not cleaned or cleaned.startswith("-"):
        return None
    if not _SAFE_DEVICE_ID_RE.fullmatch(cleaned):
        return None
    return cleaned


def _list_pipewire_output_devices() -> list[dict[str, Any]]:
    """Query PipeWire sinks via wpctl when sounddevice is unavailable."""
    wpctl = shutil.which("wpctl")
    if not wpctl:
        return []
    try:
        proc = subprocess.run(
            [wpctl, "status"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _LOG.debug("wpctl status failed: %s", exc)
        return []
    if proc.returncode != 0:
        return []

    out: list[dict[str, Any]] = []
    in_audio = False
    in_sinks = False
    for raw_line in proc.stdout.splitlines():
        stripped = raw_line.strip()
        if stripped == "Audio":
            in_audio = True
            in_sinks = False
            continue
        if in_audio and stripped in {"Video", "Settings"}:
            break
        if not in_audio:
            continue
        cleaned = raw_line.replace("│", " ").replace("├─", " ").replace("└─", " ")
        if "Sinks:" in cleaned:
            in_sinks = True
            continue
        if in_sinks and any(
            hdr in cleaned for hdr in ("Sources:", "Filters:", "Streams:", "Devices:", "Endpoints:")
        ):
            in_sinks = False
            continue
        if not in_sinks:
            continue
        match = _PIPEWIRE_SINK_RE.match(cleaned)
        if not match:
            continue
        is_default = bool(match.group(1))
        sink_id = match.group(2)
        name = match.group(3).strip()[:120]
        out.append(
            {
                "id": sink_id,
                "name": name,
                "channels": 2,
                "is_default": is_default,
            }
        )
    return out[:32]


def _load_sounddevice() -> Any | None:
    try:
        import sounddevice as sd  # type: ignore[import-not-found]

        return sd
    except (ImportError, OSError):
        return None


def detect_capture_backend() -> str:
    """Return available audio input backend without crashing when PortAudio is absent."""
    sd = _load_sounddevice()
    if sd is not None:
        try:
            devices = sd.query_devices()
            if any(int(d.get("max_input_channels", 0)) > 0 for d in devices):
                return "sounddevice"
        except (OSError, RuntimeError, ValueError) as exc:
            _LOG.debug("sounddevice input detection failed: %s", exc)
    if shutil.which("pw-record"):
        return "pipewire"
    if shutil.which("arecord"):
        return "alsa"
    return "unavailable"


def list_input_devices() -> list[dict[str, Any]]:
    """Return bounded metadata of available audio input devices without crashing."""
    sd = _load_sounddevice()
    if sd is None:
        return []
    out: list[dict[str, Any]] = []
    try:
        devices = sd.query_devices()
        default_in = None
        try:
            default_pair = sd.default.device
            if isinstance(default_pair, (list, tuple)) and len(default_pair) >= 1:
                default_in = int(default_pair[0])
        except (TypeError, ValueError, AttributeError):
            default_in = None
        for idx, d in enumerate(devices[:32]):
            channels = int(d.get("max_input_channels", 0))
            if channels > 0:
                out.append(
                    {
                        "id": str(idx),
                        "name": str(d.get("name", f"Input {idx}"))[:120],
                        "channels": channels,
                        "is_default": default_in == idx,
                    }
                )
    except (OSError, RuntimeError, ValueError) as exc:
        _LOG.debug("sounddevice device enumeration failed: %s", exc)
    return out


def list_output_devices() -> list[dict[str, Any]]:
    """Return bounded metadata of available audio output devices without crashing."""
    sd = _load_sounddevice()
    if sd is None:
        return _list_pipewire_output_devices()
    out: list[dict[str, Any]] = []
    try:
        devices = sd.query_devices()
        default_out = None
        try:
            default_pair = sd.default.device
            if isinstance(default_pair, (list, tuple)) and len(default_pair) >= 2:
                default_out = int(default_pair[1])
        except (TypeError, ValueError, AttributeError):
            default_out = None
        for idx, d in enumerate(devices[:32]):
            channels = int(d.get("max_output_channels", 0))
            if channels > 0:
                out.append(
                    {
                        "id": str(idx),
                        "name": str(d.get("name", f"Output {idx}"))[:120],
                        "channels": channels,
                        "is_default": default_out == idx,
                    }
                )
    except (OSError, RuntimeError, ValueError) as exc:
        _LOG.debug("sounddevice output device enumeration failed: %s", exc)
    return out or _list_pipewire_output_devices()


def _resample_mono_linear(
    samples: array.array, src_rate: int, target_rate: int
) -> array.array:
    """Resample 16-bit signed mono samples via linear interpolation."""
    src_n = len(samples)
    if src_n == 0 or src_rate == target_rate:
        return samples
    if src_n == 1:
        dst_n = max(1, int(round(target_rate / src_rate)))
        return array.array("h", [samples[0]] * dst_n)
    dst_n = max(1, int(round(src_n * target_rate / src_rate)))
    step = src_rate / target_rate
    last_idx = src_n - 1
    out = array.array("h")
    out_append = out.append
    for i in range(dst_n):
        pos = i * step
        idx0 = int(pos)
        if idx0 >= last_idx:
            out_append(samples[last_idx])
        else:
            frac = pos - idx0
            s0 = samples[idx0]
            s1 = samples[idx0 + 1]
            val = int(round(s0 + (s1 - s0) * frac))
            if val > 32767:
                val = 32767
            elif val < -32768:
                val = -32768
            out_append(val)
    return out


def normalize_wav_for_playback(
    wav_bytes: bytes,
    target_rate: int = DEFAULT_PLAYBACK_SAMPLE_RATE,
    lead_in_ms: int = DEFAULT_LEAD_IN_MS,
) -> bytes:
    """Normalize 16-bit PCM WAV to target_rate Hz stereo with a lead-in silence pad."""
    if not isinstance(wav_bytes, (bytes, bytearray)) or target_rate <= 0:
        _LOG.warning("normalize_wav_for_playback received invalid input or target_rate=%r", target_rate)
        return bytes(wav_bytes) if isinstance(wav_bytes, bytearray) else wav_bytes

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            comptype = wf.getcomptype()
            frames = wf.readframes(wf.getnframes())
    except (wave.Error, EOFError, ValueError) as exc:
        _LOG.warning("Invalid WAV input for normalization: %s", exc)
        return wav_bytes

    if sampwidth != SAMPLE_WIDTH_BYTES or comptype != "NONE" or nchannels < 1 or framerate <= 0:
        _LOG.warning(
            "Unsupported WAV format (ch=%s, width=%s, rate=%s, comp=%s); returning untouched",
            nchannels,
            sampwidth,
            framerate,
            comptype,
        )
        return wav_bytes

    usable = len(frames) - (len(frames) % (SAMPLE_WIDTH_BYTES * nchannels))
    samples = array.array("h")
    if usable > 0:
        samples.frombytes(frames[:usable])
        if sys.byteorder != "little":
            samples.byteswap()

    if nchannels == 1:
        mono_resampled = _resample_mono_linear(samples, framerate, target_rate)
        stereo = array.array("h")
        stereo_extend = stereo.extend
        for s in mono_resampled:
            stereo_extend((s, s))
    else:
        left_in = samples[0::nchannels]
        right_in = samples[1::nchannels]
        left_out = _resample_mono_linear(left_in, framerate, target_rate)
        right_out = _resample_mono_linear(right_in, framerate, target_rate)
        pair_count = min(len(left_out), len(right_out))
        stereo = array.array("h")
        stereo_extend = stereo.extend
        for i in range(pair_count):
            stereo_extend((left_out[i], right_out[i]))

    clamped_pad_ms = max(0, min(int(lead_in_ms), 5000))
    lead_in_frames = (target_rate * clamped_pad_ms) // 1000
    padded = array.array("h", [0] * (lead_in_frames * 2))
    padded.extend(stereo)
    if sys.byteorder != "little":
        padded.byteswap()

    buf = io.BytesIO()
    with wave.open(buf, "wb") as out_wf:
        out_wf.setnchannels(2)
        out_wf.setsampwidth(SAMPLE_WIDTH_BYTES)
        out_wf.setframerate(target_rate)
        out_wf.writeframes(padded.tobytes())
    return buf.getvalue()


def scale_wav_volume(wav_bytes: bytes, volume: float) -> bytes:
    """Scale 16-bit PCM WAV frames by [0.0, 1.0] in memory."""
    clamped = max(0.0, min(1.0, float(volume)))
    if clamped >= 0.999:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except wave.Error:
        return wav_bytes
    if sampwidth != SAMPLE_WIDTH_BYTES or not frames:
        return wav_bytes
    samples = array.array("h")
    samples.frombytes(frames)
    scaled = array.array("h", (max(-32768, min(32767, int(s * clamped))) for s in samples))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out_wf:
        out_wf.setnchannels(nchannels)
        out_wf.setsampwidth(sampwidth)
        out_wf.setframerate(framerate)
        out_wf.writeframes(scaled.tobytes())
    return buf.getvalue()


def detect_playback_backend() -> str:
    """Return available audio output backend across Linux (PulseAudio/PipeWire/ALSA) and Windows."""
    if os.name == "posix":
        if shutil.which("paplay"):
            return "pulseaudio"
        if shutil.which("pw-play"):
            return "pipewire"
        sd = _load_sounddevice()
        if sd is not None:
            try:
                devices = sd.query_devices()
                if any(int(d.get("max_output_channels", 0)) > 0 for d in devices):
                    return "sounddevice"
            except (OSError, RuntimeError, ValueError) as exc:
                _LOG.debug("sounddevice output detection failed: %s", exc)
        if shutil.which("aplay"):
            return "alsa"
        return "unavailable"

    sd = _load_sounddevice()
    if sd is not None:
        try:
            devices = sd.query_devices()
            if any(int(d.get("max_output_channels", 0)) > 0 for d in devices):
                return "sounddevice"
        except (OSError, RuntimeError, ValueError) as exc:
            _LOG.debug("sounddevice output detection failed: %s", exc)
    if os.name == "nt":
        return "winsound"
    return "unavailable"


def compute_rms_16bit(pcm_bytes: bytes) -> float:
    """Compute normalized [0.0, 1.0] RMS energy of little-endian 16-bit signed mono PCM."""
    usable = len(pcm_bytes) - (len(pcm_bytes) % SAMPLE_WIDTH_BYTES)
    if usable <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if not samples:
        return 0.0
    sq_sum = sum(float(s) * float(s) for s in samples)
    return math.sqrt(sq_sum / len(samples)) / 32768.0


def trim_silence_vad(
    pcm_bytes: bytes,
    *,
    sample_rate: int = SAMPLE_RATE,
    frame_ms: int = 30,
    rms_threshold: float = 0.015,
    padding_ms: int = 180,
) -> tuple[bytes, bool]:
    """Trim leading and trailing silence using frame-level RMS VAD."""
    frame_samples = max(1, (sample_rate * frame_ms) // 1000)
    frame_bytes = frame_samples * SAMPLE_WIDTH_BYTES
    usable = len(pcm_bytes) - (len(pcm_bytes) % SAMPLE_WIDTH_BYTES)
    if usable < frame_bytes:
        rms = compute_rms_16bit(pcm_bytes)
        return (pcm_bytes[:usable], rms >= rms_threshold)

    active_indices: list[int] = []
    num_frames = usable // frame_bytes
    for idx in range(num_frames):
        chunk = pcm_bytes[idx * frame_bytes : (idx + 1) * frame_bytes]
        if compute_rms_16bit(chunk) >= rms_threshold:
            active_indices.append(idx)

    if not active_indices:
        return b"", False

    pad_frames = max(0, padding_ms // frame_ms)
    start_frame = max(0, active_indices[0] - pad_frames)
    end_frame = min(num_frames, active_indices[-1] + pad_frames + 1)
    return pcm_bytes[start_frame * frame_bytes : end_frame * frame_bytes], True


def pcm_to_wav_bytes(pcm_bytes: bytes, *, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit mono PCM bytes into an in-memory RIFF WAV container."""
    usable = len(pcm_bytes) - (len(pcm_bytes) % SAMPLE_WIDTH_BYTES)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(SAMPLE_WIDTH_BYTES)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes[:usable])
    return buf.getvalue()


class AudioRecorder:
    """Single-session bounded audio recorder with silence VAD auto-stop."""

    def __init__(self, *, max_seconds: int = 30, sample_rate: int = SAMPLE_RATE) -> None:
        self._max_seconds = max(3, min(int(max_seconds), 30))
        self._sample_rate = sample_rate
        self._lock = asyncio.Lock()
        self._bytes_lock = threading.Lock()
        self._recorded_bytes = 0
        self._active = False
        self._backend = "unavailable"
        self._chunks: list[bytes] = []
        self._proc: asyncio.subprocess.Process | None = None
        self._sd_stream: Any = None
        self._reader_task: asyncio.Task[None] | None = None

    @property
    def is_recording(self) -> bool:
        return self._active

    async def start(self, *, device: str | None = None) -> dict[str, Any]:
        """Start capturing mono 16 kHz s16le audio from the local microphone."""
        async with self._lock:
            if self._active:
                raise PolicyViolationError("Voice recording is already active")
            backend = detect_capture_backend()
            if backend == "unavailable":
                raise PolicyViolationError(
                    "No audio capture backend available (sounddevice/pw-record/arecord missing)"
                )
            with self._bytes_lock:
                self._chunks = []
                self._recorded_bytes = 0
            self._backend = backend
            self._active = True
            max_bytes = min(
                MAX_AUDIO_BYTES, self._max_seconds * self._sample_rate * SAMPLE_WIDTH_BYTES
            )

            if backend == "sounddevice":
                sd = _load_sounddevice()
                if sd is None:
                    self._active = False
                    raise PolicyViolationError("sounddevice unavailable")

                def _callback(indata: Any, _frames: int, _time: Any, _status: Any) -> None:
                    if not self._active:
                        return
                    raw = bytes(indata)
                    with self._bytes_lock:
                        if self._recorded_bytes + len(raw) <= max_bytes:
                            self._chunks.append(raw)
                            self._recorded_bytes += len(raw)

                stream: Any = None
                try:
                    stream_kwargs: dict[str, Any] = {
                        "samplerate": self._sample_rate,
                        "channels": 1,
                        "dtype": "int16",
                        "callback": _callback,
                    }
                    if device is not None and str(device).strip():
                        cleaned_dev = str(device).strip()
                        stream_kwargs["device"] = (
                            int(cleaned_dev) if cleaned_dev.isdigit() else cleaned_dev
                        )
                    stream = sd.RawInputStream(**stream_kwargs)
                    stream.start()
                    self._sd_stream = stream
                except Exception:
                    self._active = False
                    self._sd_stream = None
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            _LOG.debug("Failed closing aborted sounddevice stream")
                    raise
            else:
                if backend == "pipewire":
                    pw = shutil.which("pw-record") or "pw-record"
                    argv = [
                        pw,
                        "--rate",
                        str(self._sample_rate),
                        "--channels",
                        "1",
                        "--format",
                        "s16",
                        "-",
                    ]
                else:
                    ar = shutil.which("arecord") or "arecord"
                    argv = [
                        ar,
                        "-q",
                        "-t",
                        "raw",
                        "-f",
                        "S16_LE",
                        "-r",
                        str(self._sample_rate),
                        "-c",
                        "1",
                        "-",
                    ]
                try:
                    self._proc = await asyncio.create_subprocess_exec(
                        *argv,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    self._reader_task = asyncio.create_task(self._read_process_stdout())
                except Exception:
                    self._active = False
                    self._proc = None
                    raise

            return {
                "recording": True,
                "backend": backend,
                "sample_rate": self._sample_rate,
                "max_seconds": self._max_seconds,
            }

    async def _read_process_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        max_bytes = min(MAX_AUDIO_BYTES, self._max_seconds * self._sample_rate * SAMPLE_WIDTH_BYTES)
        total = 0
        speech_seen = False
        silent_bytes = 0
        silence_limit_bytes = int(1.5 * self._sample_rate * SAMPLE_WIDTH_BYTES)
        try:
            while self._active and total < max_bytes:
                chunk = await proc.stdout.read(3200)
                if not chunk:
                    break
                with self._bytes_lock:
                    self._chunks.append(chunk)
                    self._recorded_bytes += len(chunk)
                total += len(chunk)
                rms = compute_rms_16bit(chunk)
                if rms >= 0.015:
                    speech_seen = True
                    silent_bytes = 0
                elif speech_seen:
                    silent_bytes += len(chunk)
                    if silent_bytes >= silence_limit_bytes:
                        break
        except asyncio.CancelledError:
            pass
        finally:
            if proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except ProcessLookupError:
                    pass
                except TimeoutError:
                    try:
                        proc.kill()
                        await proc.wait()
                    except ProcessLookupError:
                        pass

    async def stop(self) -> bytes:
        """Stop capture and return raw 16-bit mono PCM bytes."""
        async with self._lock:
            if not self._active:
                raise PolicyViolationError("No active voice recording to stop")
            self._active = False
            if self._sd_stream is not None:
                try:
                    self._sd_stream.stop()
                    self._sd_stream.close()
                finally:
                    self._sd_stream = None
            if self._proc is not None:
                if self._proc.returncode is None:
                    try:
                        self._proc.terminate()
                        await asyncio.wait_for(self._proc.wait(), timeout=1.5)
                    except ProcessLookupError:
                        pass
                    except TimeoutError:
                        try:
                            self._proc.kill()
                            await self._proc.wait()
                        except ProcessLookupError:
                            pass
                self._proc = None
            if self._reader_task is not None:
                if not self._reader_task.done():
                    self._reader_task.cancel()
                    try:
                        await self._reader_task
                    except asyncio.CancelledError:
                        pass
                self._reader_task = None
            with self._bytes_lock:
                return b"".join(self._chunks)


class AudioPlayer:
    """Cancellable cross-platform WAV playback controller."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._proc: asyncio.subprocess.Process | None = None
        self._playing = False
        self._play_id = 0

    @property
    def is_playing(self) -> bool:
        return self._playing

    async def play_wav(
        self,
        wav_bytes: bytes,
        *,
        volume: float = 1.0,
        device: str | None = None,
        target_rate: int = DEFAULT_PLAYBACK_SAMPLE_RATE,
        lead_in_ms: int = DEFAULT_LEAD_IN_MS,
    ) -> dict[str, Any]:
        """Play WAV bytes using available backend and allow instant cancellation."""
        backend = detect_playback_backend()
        if backend == "unavailable":
            return {"played": False, "backend": "unavailable", "error": "No audio output backend"}
        normalized_wav = normalize_wav_for_playback(
            wav_bytes, target_rate=target_rate, lead_in_ms=lead_in_ms
        )
        prepared_wav = scale_wav_volume(normalized_wav, volume)

        async with self._lock:
            await self._stop_locked()
            self._play_id += 1
            my_id = self._play_id
            self._playing = True

        if backend == "sounddevice":
            sd = _load_sounddevice()
            if sd is None:
                async with self._lock:
                    if self._play_id == my_id:
                        self._playing = False
                return {"played": False, "backend": "unavailable", "error": "sounddevice error"}
            try:
                import numpy as np

                with wave.open(io.BytesIO(prepared_wav), "rb") as wf:
                    rate = wf.getframerate()
                    channels = wf.getnchannels()
                    frames = wf.readframes(wf.getnframes())
                    play_arr: Any = np.frombuffer(frames, dtype=np.int16)
                    if channels > 1:
                        play_arr = play_arr.reshape(-1, channels)

                play_kwargs: dict[str, Any] = {"samplerate": rate}
                if device is not None and str(device).strip():
                    cleaned_dev = str(device).strip()
                    play_kwargs["device"] = (
                        int(cleaned_dev) if cleaned_dev.isdigit() else cleaned_dev
                    )

                def _play() -> None:
                    sd.play(play_arr, **play_kwargs)
                    sd.wait()

                await asyncio.to_thread(_play)
                return {"played": True, "backend": "sounddevice", "error": None}
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                _LOG.debug("sounddevice playback failed: %s", exc)
                return {"played": False, "backend": "sounddevice", "error": str(exc)}
            finally:
                async with self._lock:
                    if self._play_id == my_id:
                        self._playing = False

        if backend == "winsound" and os.name == "nt":
            winsound: Any = importlib.import_module("winsound")

            try:
                await asyncio.to_thread(
                    winsound.PlaySound, prepared_wav, winsound.SND_MEMORY
                )
                return {"played": True, "backend": "winsound", "error": None}
            finally:
                async with self._lock:
                    if self._play_id == my_id:
                        self._playing = False

        if backend == "pulseaudio":
            bin_name = "paplay"
        elif backend == "pipewire":
            bin_name = "pw-play"
        else:
            bin_name = "aplay"
        exe = shutil.which(bin_name)
        if not exe:
            async with self._lock:
                if self._play_id == my_id:
                    self._playing = False
            return {"played": False, "backend": "unavailable", "error": f"{bin_name} missing"}
        safe_dev = _sanitize_device_target(device)
        if backend == "pulseaudio":
            argv = [exe, f"--device={safe_dev}"] if safe_dev else [exe]
        elif backend == "pipewire":
            argv = [exe, "--target", safe_dev, "-"] if safe_dev else [exe, "-"]
        else:
            argv = [exe, "-q", "-D", safe_dev, "-"] if safe_dev else [exe, "-q", "-"]
        async with self._lock:
            if self._play_id != my_id:
                return {"played": False, "backend": backend, "error": "Playback cancelled"}
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            self._proc = proc
        try:
            _, stderr_bytes = await asyncio.wait_for(
                proc.communicate(input=prepared_wav), timeout=60.0
            )
            err_msg: str | None = None
            if proc.returncode != 0:
                stderr_text = (stderr_bytes or b"").decode("utf-8", errors="ignore").strip()
                err_msg = (
                    f"{bin_name} exited {proc.returncode}: {stderr_text[:200]}"
                    if stderr_text
                    else f"{bin_name} exited {proc.returncode}"
                )
            return {
                "played": proc.returncode == 0,
                "backend": backend,
                "error": err_msg,
            }
        except TimeoutError:
            async with self._lock:
                if self._play_id == my_id:
                    await self._stop_locked()
            return {"played": False, "backend": backend, "error": "Audio playback timed out"}
        finally:
            async with self._lock:
                if self._play_id == my_id:
                    self._proc = None
                    self._playing = False

    async def _stop_locked(self) -> bool:
        self._play_id += 1
        stopped = bool(self._playing)
        sd = _load_sounddevice()
        if sd is not None:
            try:
                sd.stop()
                stopped = True
            except (OSError, RuntimeError, ValueError) as exc:
                _LOG.debug("sounddevice stop failed: %s", exc)
        if os.name == "nt":
            try:
                winsound: Any = importlib.import_module("winsound")
                winsound.PlaySound(None, winsound.SND_PURGE)
                stopped = True
            except (ImportError, OSError, RuntimeError) as exc:
                _LOG.debug("winsound purge failed: %s", exc)
        if self._proc is not None and self._proc.returncode is None:
            try:
                self._proc.terminate()
                await asyncio.wait_for(self._proc.wait(), timeout=1.0)
            except ProcessLookupError:
                pass
            except TimeoutError:
                try:
                    self._proc.kill()
                    await self._proc.wait()
                except ProcessLookupError:
                    pass
            stopped = True
        self._proc = None
        self._playing = False
        return stopped

    async def stop(self) -> bool:
        """Immediately halt any active audio playback."""
        async with self._lock:
            return await self._stop_locked()
