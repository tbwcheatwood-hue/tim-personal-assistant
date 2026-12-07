import React, { useEffect, useState } from "react";
import { RefreshCw, Settings2, Square, Volume2, AlertTriangle } from "lucide-react";
import { bridgeApi } from "../api";
import { chatStore, useChatSelector } from "../stores/chatStore";
import { kayockVoiceStore, useKayockVoiceSelector } from "../stores/kayockVoiceStore";
import type { KayockVoiceMode, UserSettings } from "../types";
import { MechanicalSwitch } from "./MechanicalSwitch";

interface KayockVoiceMenuProps {
  settings: UserSettings | null;
  busy: boolean;
  onSaveSettings: (patch: Partial<UserSettings>) => Promise<void>;
  onRefreshDevices: () => Promise<void>;
}

export const KayockVoiceMenu: React.FC<KayockVoiceMenuProps> = React.memo(
  ({ settings, busy, onSaveSettings, onRefreshDevices }) => {
    const kvStatus = useKayockVoiceSelector((s) => s.status);
    const kvVoices = useKayockVoiceSelector((s) => s.voices);
    const outputDevices = useKayockVoiceSelector((s) => s.outputDevices);
    const testing = useKayockVoiceSelector((s) => s.testing);
    const loadingVoices = useKayockVoiceSelector((s) => s.loadingVoices);
    const storeError = useKayockVoiceSelector((s) => s.error);
    const voiceStatus = useChatSelector((s) => s.voiceStatus);
    const ttsPreview = useChatSelector((s) => s.ttsPreview);

    const [enabled, setEnabled] = useState(settings?.kayock_voice_enabled ?? true);
    const [mode, setMode] = useState<KayockVoiceMode>(
      settings?.kayock_voice_mode ?? "openai_adapter"
    );
    const [baseUrl, setBaseUrl] = useState(
      settings?.kayock_voice_base_url ?? "http://127.0.0.1:8768"
    );
    const [defaultVoice, setDefaultVoice] = useState(
      settings?.kayock_voice_default_voice ?? "father_fox"
    );
    const [speed, setSpeed] = useState(settings?.kayock_voice_speed ?? 1.0);
    const [volume, setVolume] = useState(settings?.kayock_voice_volume ?? 1.0);
    const [outputDevice, setOutputDevice] = useState<string>(
      settings?.kayock_voice_output_device ?? ""
    );
    const [requirePreview, setRequirePreview] = useState(settings?.require_tts_preview ?? true);
    const [autoSpeak, setAutoSpeak] = useState(settings?.kayock_voice_auto_speak ?? false);
    const [rvcMemorySafe, setRvcMemorySafe] = useState(
      settings?.kayock_voice_rvc_memory_safe ?? true
    );
    const [testPhrase, setTestPhrase] = useState(
      "Kayock Voice online. All bridge safety systems nominal."
    );
    const [localMessage, setLocalMessage] = useState<string | null>(null);
    const [localError, setLocalError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    useEffect(() => {
      if (!settings) return;
      setEnabled(settings.kayock_voice_enabled ?? true);
      setMode(settings.kayock_voice_mode ?? "openai_adapter");
      setBaseUrl(settings.kayock_voice_base_url ?? "http://127.0.0.1:8768");
      setDefaultVoice(settings.kayock_voice_default_voice ?? "father_fox");
      setSpeed(settings.kayock_voice_speed ?? 1.0);
      setVolume(settings.kayock_voice_volume ?? 1.0);
      setOutputDevice(settings.kayock_voice_output_device ?? "");
      setRequirePreview(settings.require_tts_preview ?? true);
      setAutoSpeak(settings.kayock_voice_auto_speak ?? false);
      setRvcMemorySafe(settings.kayock_voice_rvc_memory_safe ?? true);
    }, [settings]);

    useEffect(() => {
      void kayockVoiceStore.refreshAll();
    }, []);

    const isLive = kvStatus?.status === "healthy";
    const statusPillClass = isLive
      ? kvStatus?.simulated
        ? "badge badge-simulated"
        : "badge badge-live"
      : "badge badge-unavailable";

    const handleModeChange = (nextMode: KayockVoiceMode) => {
      setMode(nextMode);
      if (
        nextMode === "native" &&
        baseUrl.trim() === "http://127.0.0.1:8768"
      ) {
        setBaseUrl("https://127.0.0.1:8766");
      } else if (
        nextMode === "openai_adapter" &&
        baseUrl.trim() === "https://127.0.0.1:8766"
      ) {
        setBaseUrl("http://127.0.0.1:8768");
      }
    };

    const handleSave = async () => {
      setSaving(true);
      setLocalError(null);
      setLocalMessage(null);
      try {
        await onSaveSettings({
          kayock_voice_enabled: enabled,
          kayock_voice_mode: mode,
          kayock_voice_base_url: baseUrl.trim(),
          kayock_voice_default_voice: defaultVoice,
          kayock_voice_speed: speed,
          kayock_voice_volume: volume,
          kayock_voice_output_device: outputDevice.trim() || null,
          require_tts_preview: requirePreview,
          kayock_voice_auto_speak: autoSpeak,
          kayock_voice_rvc_memory_safe: rvcMemorySafe,
          tts_engine: enabled ? "kayock-voice" : "auto"
        });
        setLocalMessage("Kayock Voice settings saved and applied.");
      } catch (err) {
        setLocalError(err instanceof Error ? err.message : String(err));
      } finally {
        setSaving(false);
      }
    };

    const handlePreviewOrSpeak = async () => {
      setLocalError(null);
      setLocalMessage(null);
      try {
        const res = await bridgeApi.kayockVoicePreviewSpeak({
          text: testPhrase,
          voice: defaultVoice,
          speed,
          consentGranted: requirePreview ? false : Boolean(voiceStatus?.tts_consent)
        });
        if ("preview_id" in res && res.preview_id && !("played" in res)) {
          chatStore.stagePreview(res);
          if (voiceStatus?.muted) {
            setLocalError("Audio is currently muted — unmute Audio below before playing.");
          } else {
            setLocalMessage(`Preview ready (${defaultVoice}) — approve playback below.`);
          }
        } else if ("played" in res) {
          if (res.played) {
            setLocalMessage(`Played voice test (${res.voice ?? defaultVoice}).`);
          } else {
            setLocalError(
              res.status === "muted"
                ? "Audio is currently muted — unmute Audio below to hear playback."
                : `Playback unavailable: ${res.error ?? res.status}`
            );
          }
        }
      } catch (err) {
        setLocalError(err instanceof Error ? err.message : String(err));
      }
    };

    const piperVoices = kvVoices?.categories.piper ?? [];
    const specialVoices = kvVoices?.categories.special_rvc ?? [];
    const profileVoices = kvVoices?.categories.profiles ?? [];
    const kokoroVoices = kvVoices?.categories.kokoro ?? [];
    const hasSelectedInCatalog = Boolean(
      kvVoices?.voices.some((v) => v.id === defaultVoice)
    );
    const activeVoiceIsRvc = specialVoices.some((v) => v.id === defaultVoice);

    return (
      <div data-testid="kayock-voice-menu">
        <div className="card">
          <div className="chat-toolbar">
            <div>
              <h3>
                <Settings2 size={15} aria-hidden="true" /> Kayock Voice Connection &amp; Engine Mode
              </h3>
              <span className="muted-note">
                Allowlisted localhost/LAN synthesis via Piper, Kokoro ONNX, or RVC.
              </span>
            </div>
            <div className="safety-right">
              <span className={statusPillClass} data-testid="kayock-status-pill">
                {isLive
                  ? kvStatus?.simulated
                    ? "SIMULATED"
                    : `LIVE (${kvStatus.latency_ms} ms)`
                  : "UNAVAILABLE"}
              </span>
              <button
                type="button"
                className="btn btn-sm"
                disabled={testing || busy}
                onClick={() => void kayockVoiceStore.testConnection(mode, baseUrl)}
                data-testid="kayock-test-btn"
              >
                <RefreshCw size={12} aria-hidden="true" />
                <span>{testing ? "Testing..." : "Test Connection"}</span>
              </button>
            </div>
          </div>

          {!isLive ? (
            <div className="unavailable-card" data-testid="kayock-unavailable-banner">
              <span>
                <span className="badge badge-unavailable">UNAVAILABLE</span>{" "}
                {storeError ??
                  kvStatus?.error ??
                  "Kayock Voice server is not reachable at this endpoint."}
              </span>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void kayockVoiceStore.refreshAll()}
                data-testid="kayock-retry-btn"
              >
                Retry
              </button>
            </div>
          ) : null}

          {localError ? <div className="error-banner">{localError}</div> : null}
          {localMessage ? (
            <div className="card" data-testid="kayock-notice">
              <span className="badge badge-live">OK</span> <span>{localMessage}</span>
            </div>
          ) : null}

          <div className="settings-grid">
            <label className="settings-field">
              <span>Endpoint Mode</span>
              <select
                className="select-input"
                value={mode}
                data-testid="kayock-mode-select"
                onChange={(e) => handleModeChange(e.target.value as KayockVoiceMode)}
              >
                <option value="openai_adapter">OpenAI Speech Adapter (:8768 HTTP)</option>
                <option value="native">Native Kayock Voice Server (:8766 HTTPS)</option>
              </select>
            </label>

            <label className="settings-field">
              <span>Allowlisted Kayock Voice Base URL</span>
              <input
                type="text"
                className="text-input mono"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                data-testid="kayock-base-url-input"
              />
            </label>
          </div>

          <div className="settings-toggle-list">
            <MechanicalSwitch
              label="RVC Memory-Safe Mode (RVC_CUDA_GRAPH=0)"
              description={
                kvStatus?.rvc_memory_safe?.rvc_cuda_graph_disabled
                  ? "Systemd drop-in detected: RVC_CUDA_GRAPH=0 active to protect LLM VRAM."
                  : "Warning: Keep ON or use Piper voices when sharing GPU VRAM with LM Studio / Temu Borg."
              }
              checked={rvcMemorySafe}
              spread
              variant="accent"
              testId="kayock-rvc-safe-switch"
              onChange={setRvcMemorySafe}
            />
          </div>

          {!rvcMemorySafe || activeVoiceIsRvc ? (
            <div className="error-banner" data-testid="kayock-vram-warning">
              <AlertTriangle size={14} aria-hidden="true" /> RVC models share GPU VRAM with local
              inference. Enable <code>kayock-voice.rvc-memory-safe.conf</code> or select a
              lightweight Piper voice (`picard`, `data`, `federation_computer`).
            </div>
          ) : null}
        </div>

        <div className="card">
          <div className="chat-toolbar">
            <h3>Voice &amp; Profile Picker</h3>
            <button
              type="button"
              className="btn btn-sm"
              disabled={loadingVoices}
              onClick={() => void kayockVoiceStore.refreshVoices()}
              data-testid="kayock-reload-voices-btn"
            >
              <RefreshCw size={12} aria-hidden="true" />
              <span>{loadingVoices ? "Reloading..." : "Reload Voices"}</span>
            </button>
          </div>

          <div className="settings-grid">
            <label className="settings-field">
              <span>Default Assistant Voice</span>
              <select
                className="select-input"
                value={defaultVoice}
                onChange={(e) => setDefaultVoice(e.target.value)}
                data-testid="kayock-voice-select"
              >
                {!hasSelectedInCatalog ? (
                  <option value={defaultVoice}>{defaultVoice} (configured default)</option>
                ) : null}
                {piperVoices.length > 0 ? (
                  <optgroup label={`Piper Voices (${piperVoices.length})`}>
                    {piperVoices.map((v) => (
                      <option key={`piper-${v.id}`} value={v.id}>
                        {v.name} ({v.id})
                      </option>
                    ))}
                  </optgroup>
                ) : null}
                {specialVoices.length > 0 ? (
                  <optgroup label={`Special / RVC Voices (${specialVoices.length})`}>
                    {specialVoices.map((v) => (
                      <option key={`rvc-${v.id}`} value={v.id}>
                        {v.name} [RVC]
                      </option>
                    ))}
                  </optgroup>
                ) : null}
                {profileVoices.length > 0 ? (
                  <optgroup label={`Profiles (${profileVoices.length})`}>
                    {profileVoices.map((v) => (
                      <option key={`prof-${v.id}`} value={v.id}>
                        {v.name} ({v.id})
                      </option>
                    ))}
                  </optgroup>
                ) : null}
                {kokoroVoices.length > 0 ? (
                  <optgroup label={`Kokoro Voices (${kokoroVoices.length})`}>
                    {kokoroVoices.map((v) => (
                      <option key={`kokoro-${v.id}`} value={v.id}>
                        {v.name} ({v.lang})
                      </option>
                    ))}
                  </optgroup>
                ) : null}
              </select>
            </label>

            <label className="settings-field">
              <span>Test Voice Phrase</span>
              <div className="action-row">
                <input
                  type="text"
                  className="text-input settings-wide-input"
                  value={testPhrase}
                  onChange={(e) => setTestPhrase(e.target.value)}
                  data-testid="kayock-test-phrase-input"
                />
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => void handlePreviewOrSpeak()}
                  data-testid="kayock-preview-voice-btn"
                >
                  <Volume2 size={14} aria-hidden="true" />
                  <span>Preview / Test Voice</span>
                </button>
              </div>
            </label>
          </div>

          {ttsPreview ? (
            <div className="approval-card" data-testid="kayock-staged-preview">
              <div className="chat-toolbar">
                <span>
                  <strong>Staged Preview:</strong> {ttsPreview.text}
                </span>
                <div className="safety-right">
                  <button
                    type="button"
                    className="btn btn-sm btn-success"
                    onClick={() => {
                      void (async () => {
                        setLocalError(null);
                        setLocalMessage(null);
                        const res = await chatStore.playPreview(ttsPreview.preview_id);
                        if (res) {
                          if (res.played) {
                            setLocalMessage(`Played voice test (${res.voice ?? defaultVoice}).`);
                          } else {
                            setLocalError(
                              res.status === "muted"
                                ? "Audio is currently muted — unmute Audio below to hear playback."
                                : `Playback unavailable: ${res.error ?? res.status}`
                            );
                          }
                        }
                      })();
                    }}
                  >
                    Play Preview
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => chatStore.dismissPreview()}
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            </div>
          ) : null}
        </div>

        <div className="card">
          <h3>Playback, Consent &amp; Audio Controls</h3>
          <div className="settings-toggle-list">
            <MechanicalSwitch
              label="Enable Kayock Voice Engine"
              description="Route assistant TTS through local Kayock Voice before Piper/spd-say fallback"
              checked={enabled}
              spread
              variant="accent"
              testId="kayock-enable-switch"
              onChange={setEnabled}
            />
            <MechanicalSwitch
              label="Require Text Preview Before Playback"
              description="Stage 05 default ON: preview text and wait for operator Play consent"
              checked={requirePreview}
              spread
              variant="accent"
              testId="kayock-preview-switch"
              onChange={setRequirePreview}
            />
            <MechanicalSwitch
              label="Auto-Speak Assistant Replies"
              description="Default OFF: stage or speak completed replies (always respects mute & preview gate)"
              checked={autoSpeak}
              spread
              testId="kayock-autospeak-switch"
              onChange={setAutoSpeak}
            />
          </div>

          <div className="settings-grid">
            <label className="settings-field">
              <span>Playback Volume ({Math.round(volume * 100)}%)</span>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={volume}
                onChange={(e) => setVolume(Number(e.target.value))}
                className="range-slider"
                data-testid="kayock-volume-slider"
              />
            </label>

            <label className="settings-field">
              <span>Speech Speed ({speed.toFixed(2)}x)</span>
              <input
                type="range"
                min={0.5}
                max={2.0}
                step={0.05}
                value={speed}
                onChange={(e) => setSpeed(Number(e.target.value))}
                className="range-slider"
                data-testid="kayock-speed-slider"
              />
            </label>

            <div className="settings-field">
              <span>Output Audio Device</span>
              <div className="action-row">
                <select
                  className="select-input"
                  value={outputDevice}
                  onChange={(e) => setOutputDevice(e.target.value)}
                  data-testid="kayock-output-device-select"
                >
                  <option value="">System Default Output</option>
                  {outputDevices.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name} ({d.channels}ch{d.is_default ? ", default" : ""})
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void onRefreshDevices()}
                >
                  Refresh
                </button>
              </div>
            </div>
          </div>

          <div className="action-row">
            <MechanicalSwitch
              label={voiceStatus?.muted ? "Audio Muted" : "Mute Audio"}
              checked={Boolean(voiceStatus?.muted)}
              compact
              testId="kayock-mute-switch"
              onChange={() => void chatStore.toggleMute()}
            />
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => void chatStore.stopPlayback()}
              data-testid="kayock-stop-btn"
            >
              <Square size={13} aria-hidden="true" />
              <span>Stop Audio Immediately</span>
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || saving}
              onClick={() => void handleSave()}
              data-testid="save-kayock-settings-btn"
            >
              {saving ? "Saving..." : "Save Kayock Voice Settings"}
            </button>
          </div>
        </div>

        <div className="card">
          <h3>Config &amp; Diagnostics (Read-Only)</h3>
          <div className="settings-grid">
            <div className="inspector-card">
              <div className="muted-note">Engines Reported</div>
              <div className="safety-left">
                <span className={`badge ${kvStatus?.engines.piper ? "badge-live" : "badge-neutral"}`}>
                  Piper
                </span>
                <span className={`badge ${kvStatus?.engines.kokoro ? "badge-live" : "badge-neutral"}`}>
                  Kokoro ({kvStatus?.kokoro_voice_count ?? 0})
                </span>
                <span className={`badge ${kvStatus?.engines.rvc ? "badge-simulated" : "badge-neutral"}`}>
                  RVC ({kvStatus?.special_voices_count ?? 0})
                </span>
              </div>
            </div>

            <div className="inspector-card">
              <div className="muted-note">Host Voice Config Paths</div>
              <div className="muted-note mono">
                voice-config: {kvStatus?.rvc_memory_safe?.voice_config_path ?? "/opt/kayock-voice/kokoro/voice-config.json"} (
                {kvStatus?.rvc_memory_safe?.voice_config_exists ? "present" : "absent"})
              </div>
              <div className="muted-note mono">
                special-voices: {kvStatus?.rvc_memory_safe?.special_voices_path ?? "/opt/kayock-voice/special-voices/special-voices.json"} (
                {kvStatus?.rvc_memory_safe?.special_voices_exists ? "present" : "absent"})
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }
);

KayockVoiceMenu.displayName = "KayockVoiceMenu";
