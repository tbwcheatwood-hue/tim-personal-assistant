import React, { useEffect, useState } from "react";
import { Mic, MicOff, Settings2, Square, Volume2 } from "lucide-react";
import { chatStore, useChatSelector } from "../stores/chatStore";
import { useKayockVoiceSelector } from "../stores/kayockVoiceStore";
import { layoutStore } from "../stores/layoutStore";
import { useSettingsSelector } from "../stores/settingsStore";
import { MechanicalSwitch } from "./MechanicalSwitch";

interface VoiceBarProps {
  sttHotkey?: string;
}

export const VoiceBar: React.FC<VoiceBarProps> = React.memo(({ sttHotkey = "Ctrl+Shift+M" }) => {
  const voiceStatus = useChatSelector((s) => s.voiceStatus);
  const recording = useChatSelector((s) => s.recording);
  const streaming = useChatSelector((s) => s.streaming);
  const ttsPreview = useChatSelector((s) => s.ttsPreview);
  const ttsPlaying = useChatSelector((s) => s.ttsPlaying);
  const lastTranscript = useChatSelector((s) => s.lastTranscript);
  const kvStatus = useKayockVoiceSelector((s) => s.status);
  const defaultVoice = useSettingsSelector(
    (s) => s.settingsData?.settings.kayock_voice_default_voice ?? "father_fox"
  );

  const [autoSubmitVoice, setAutoSubmitVoice] = useState(false);
  const [editableTranscript, setEditableTranscript] = useState("");

  useEffect(() => {
    setEditableTranscript(lastTranscript);
  }, [lastTranscript]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "m" && !streaming) {
        e.preventDefault();
        void chatStore.toggleMic(autoSubmitVoice);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [autoSubmitVoice, streaming]);

  const waveformActive = recording || ttsPlaying;

  return (
    <div className="voice-bar" data-testid="voice-bar" aria-label="Voice Controls">
      <div className="voice-bar-row">
        <div className="safety-left">
          <button
            type="button"
            className={`btn btn-sm ${recording ? "btn-danger" : ""}`}
            onClick={() => void chatStore.toggleMic(autoSubmitVoice)}
            disabled={streaming}
            data-testid="voice-mic-btn"
          >
            {recording ? <MicOff size={13} aria-hidden="true" /> : <Mic size={13} aria-hidden="true" />}
            <span>{recording ? "Stop Recording" : `Voice Mic (${sttHotkey})`}</span>
          </button>

          <div
            className={`voice-waveform ${waveformActive ? "active" : ""}`}
            aria-label={recording ? "Voice activity active" : "Voice activity idle"}
            data-testid="voice-waveform"
          >
            <span className="voice-wave-bar" />
            <span className="voice-wave-bar" />
            <span className="voice-wave-bar" />
            <span className="voice-wave-bar" />
            <span className="voice-wave-bar" />
            <span className="voice-wave-bar" />
          </div>

          <label className="muted-note settings-check-row">
            <input
              type="checkbox"
              checked={autoSubmitVoice}
              onChange={(e) => setAutoSubmitVoice(e.target.checked)}
            />
            <span>Auto-send</span>
          </label>
        </div>

        <div className="safety-right">
          <MechanicalSwitch
            label={voiceStatus?.muted ? "Voice Muted" : "Voice Mute"}
            checked={Boolean(voiceStatus?.muted)}
            compact
            testId="voice-mute-btn"
            onChange={() => void chatStore.toggleMute()}
          />

          <button
            type="button"
            className={`btn btn-sm ${voiceStatus?.tts_consent ? "btn-success" : ""}`}
            onClick={() => void chatStore.toggleTtsConsent()}
            data-testid="voice-consent-btn"
          >
            TTS Consent: {voiceStatus?.tts_consent ? "GRANTED" : "ASK FIRST"}
          </button>

          <button
            type="button"
            className={`btn btn-sm ${ttsPlaying || ttsPreview ? "btn-danger" : ""}`}
            onClick={() => void chatStore.stopPlayback()}
            data-testid="voice-stop-btn"
          >
            <Square size={12} aria-hidden="true" />
            <span>Stop Audio</span>
          </button>

          <span
            className={`badge ${kvStatus?.status === "healthy" ? "badge-live" : "badge-neutral"}`}
            data-testid="voicebar-kayock-pill"
            title="Active Kayock Voice profile & status"
          >
            KV: {defaultVoice}
          </span>

          <button
            type="button"
            className="btn btn-sm"
            aria-label="Open Kayock Voice options"
            title="Kayock Voice Options"
            onClick={() => layoutStore.openKayockVoiceOptions()}
            data-testid="voice-kayock-settings-btn"
          >
            <Settings2 size={13} aria-hidden="true" />
          </button>
        </div>
      </div>

      {editableTranscript ? (
        <div className="voice-transcript-preview" data-testid="voice-transcript-preview">
          <span className="muted-note">Transcript Preview:</span>
          <input
            type="text"
            className="text-input"
            aria-label="Editable voice transcription preview"
            value={editableTranscript}
            onChange={(e) => setEditableTranscript(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => chatStore.injectDraftText(editableTranscript)}
          >
            Apply to Prompt
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setEditableTranscript("");
              chatStore.setLastTranscript("");
            }}
          >
            Clear
          </button>
        </div>
      ) : null}

      {ttsPreview ? (
        <div className="approval-card" data-testid="tts-preview-card">
          <div className="chat-toolbar">
            <div>
              <strong>
                <Volume2 size={13} aria-hidden="true" /> TTS Preview ({ttsPreview.engine})
              </strong>
              <span className="muted-note"> — {ttsPreview.char_count} chars</span>
            </div>
            <div className="safety-right">
              <button
                type="button"
                className="btn btn-sm btn-success"
                onClick={() => void chatStore.playPreview(ttsPreview.preview_id)}
                data-testid="tts-play-btn"
              >
                Play Audio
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
          <div className="msg-text">{ttsPreview.text}</div>
        </div>
      ) : null}
    </div>
  );
});

VoiceBar.displayName = "VoiceBar";
