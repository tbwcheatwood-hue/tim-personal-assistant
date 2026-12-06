import React from "react";
import type { VoiceInputDevice } from "../../types";
import type { SettingsDraftProps } from "./types";

interface VoiceTabProps extends SettingsDraftProps {
  voiceDevices: VoiceInputDevice[];
  onRefreshVoiceDevices: () => Promise<void>;
}

export const VoiceTab: React.FC<VoiceTabProps> = ({
  current,
  setDraft,
  busy,
  runAction,
  onSaveSettings,
  voiceDevices,
  onRefreshVoiceDevices
}) => {
  return (
    <div className="card" data-testid="settings-section-voice">
      <h3>Voice &amp; Audio Pipeline</h3>
      {current ? (
        <div className="settings-grid">
          <div className="settings-field">
            <span>Input Microphone Device</span>
            <div className="action-row">
              <select
                className="select-input"
                value={current.voice_input_device ?? ""}
                onChange={(e) =>
                  setDraft({
                    ...current,
                    voice_input_device: e.target.value || null
                  })
                }
              >
                <option value="">System Default Microphone</option>
                {voiceDevices.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.channels}ch{d.is_default ? ", default" : ""})
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="btn"
                onClick={() => void onRefreshVoiceDevices()}
              >
                Refresh
              </button>
            </div>
          </div>
          <label className="settings-field">
            <span>Whisper STT Model</span>
            <select
              className="select-input"
              value={current.whisper_model}
              onChange={(e) => setDraft({ ...current, whisper_model: e.target.value })}
            >
              <option value="tiny.en">tiny.en (Fastest)</option>
              <option value="base.en">base.en (Balanced)</option>
              <option value="small.en">small.en (Higher Accuracy)</option>
            </select>
          </label>
          <label className="settings-field">
            <span>Push-to-Talk Hotkey</span>
            <input
              type="text"
              className="text-input"
              value={current.stt_hotkey}
              onChange={(e) => setDraft({ ...current, stt_hotkey: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>TTS Engine</span>
            <select
              className="select-input"
              value={current.tts_engine}
              onChange={(e) =>
                setDraft({
                  ...current,
                  tts_engine: e.target.value as "auto" | "kayock-voice" | "piper" | "spd-say"
                })
              }
            >
              <option value="auto">Auto (Kayock Voice → Piper → spd-say)</option>
              <option value="kayock-voice">Kayock Voice Engine (Primary)</option>
              <option value="piper">Piper Offline ONNX</option>
              <option value="spd-say">Speech Dispatcher (spd-say)</option>
            </select>
          </label>
          <label className="settings-check-row">
            <input
              type="checkbox"
              checked={current.require_tts_preview}
              onChange={(e) =>
                setDraft({ ...current, require_tts_preview: e.target.checked })
              }
              data-testid="setting-require-tts-preview"
            />
            <span>
              Require text preview before audio playback (Stage 05 default ON)
            </span>
          </label>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  await onSaveSettings({
                    voice_input_device: current.voice_input_device,
                    whisper_model: current.whisper_model,
                    stt_hotkey: current.stt_hotkey,
                    tts_engine: current.tts_engine,
                    require_tts_preview: current.require_tts_preview
                  });
                }, "Voice & audio settings saved.")
              }
              data-testid="save-voice-settings-btn"
            >
              Save Voice Settings
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
};
