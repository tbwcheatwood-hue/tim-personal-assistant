"""Cross-platform local voice pipeline (STT + TTS with preview-first consent)."""

from bridge.voice.audio import (
    AudioPlayer,
    AudioRecorder,
    compute_rms_16bit,
    detect_capture_backend,
    detect_playback_backend,
    normalize_wav_for_playback,
    pcm_to_wav_bytes,
    trim_silence_vad,
)
from bridge.voice.stt import STTService, detect_stt_engine
from bridge.voice.tts import MAX_TTS_CHARS, TTSService, detect_tts_engine, validate_tts_text

__all__ = [
    "AudioPlayer",
    "AudioRecorder",
    "MAX_TTS_CHARS",
    "STTService",
    "TTSService",
    "compute_rms_16bit",
    "detect_capture_backend",
    "detect_playback_backend",
    "detect_stt_engine",
    "detect_tts_engine",
    "normalize_wav_for_playback",
    "pcm_to_wav_bytes",
    "trim_silence_vad",
    "validate_tts_text",
]
