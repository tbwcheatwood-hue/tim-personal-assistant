import React, { useState } from "react";
import { Play, RefreshCw, Sunrise, Volume2, X } from "lucide-react";
import { bridgeApi } from "../api";
import { alertStore, useAlertSelector } from "../stores/alertStore";
import { useChatSelector } from "../stores/chatStore";
import { useSettingsSelector } from "../stores/settingsStore";
import { useTelemetrySelector } from "../stores/telemetryStore";
import type { VoiceTTSPreview } from "../types";

export const DailyBriefingCard: React.FC = React.memo(() => {
  const briefing = useAlertSelector((s) => s.briefing);
  const loading = useAlertSelector((s) => s.briefingLoading);
  const error = useAlertSelector((s) => s.briefingError);
  const killSwitch = useTelemetrySelector((s) => s.safety.kill_switch);
  const voiceMuted = useChatSelector((s) => s.voiceStatus?.muted ?? false);
  const requirePreview = useSettingsSelector(
    (s) => s.settingsData?.settings.require_tts_preview ?? true
  );

  const [ttsPreview, setTtsPreview] = useState<VoiceTTSPreview | null>(null);
  const [speechNotice, setSpeechNotice] = useState<string | null>(null);
  const [speechError, setSpeechError] = useState<string | null>(null);
  const [speaking, setSpeaking] = useState(false);

  const handleReadAloud = async () => {
    if (!briefing?.speech_text) return;
    setSpeechError(null);
    setSpeechNotice(null);
    if (killSwitch) {
      setSpeechError("Kill switch is active; voice playback is halted.");
      return;
    }
    if (voiceMuted) {
      setSpeechError("Voice is currently muted.");
      return;
    }
    try {
      if (requirePreview) {
        const preview = await bridgeApi.voiceTtsPreview(briefing.speech_text);
        setTtsPreview(preview);
      } else {
        setSpeaking(true);
        const res = await bridgeApi.kayockVoicePreviewSpeak({
          text: briefing.speech_text,
          consentGranted: true
        });
        if ("played" in res && !res.played) {
          setSpeechError(
            res.status === "muted"
              ? "Audio is currently muted."
              : res.error ?? "Voice playback failed."
          );
        } else {
          setSpeechNotice("Briefing playback triggered via Kayock Voice.");
        }
      }
    } catch (err) {
      setSpeechError(err instanceof Error ? err.message : String(err));
    } finally {
      setSpeaking(false);
    }
  };

  const handleConfirmPlay = async () => {
    if (!ttsPreview) return;
    setSpeaking(true);
    setSpeechError(null);
    try {
      const res = await bridgeApi.voiceTtsPlay(ttsPreview.preview_id, true);
      if (!res.played) {
        setSpeechError(
          res.status === "muted"
            ? "Audio is currently muted."
            : res.error ?? "Voice playback failed."
        );
      } else {
        setSpeechNotice("Briefing spoken via Kayock Voice.");
        setTtsPreview(null);
      }
    } catch (err) {
      setSpeechError(err instanceof Error ? err.message : String(err));
    } finally {
      setSpeaking(false);
    }
  };

  return (
    <div className="card briefing-card" data-testid="daily-briefing-card">
      <div className="card-header">
        <div className="safety-left">
          <Sunrise size={16} aria-hidden="true" />
          <h3>Daily Briefing (Read-Only)</h3>
          {briefing ? (
            <span className="badge badge-neutral">{briefing.date}</span>
          ) : null}
        </div>
        <div className="action-row">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={loading}
            onClick={() => void alertStore.refreshBriefing()}
            data-testid="briefing-refresh-btn"
          >
            <RefreshCw size={12} aria-hidden="true" />
            <span>{briefing ? "Refresh Briefing" : "Generate Daily Briefing"}</span>
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={!briefing || speaking || killSwitch || voiceMuted}
            onClick={() => void handleReadAloud()}
            data-testid="briefing-read-aloud-btn"
          >
            <Volume2 size={12} aria-hidden="true" />
            <span>Read Aloud via Kayock Voice</span>
          </button>
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}
      {speechError ? <div className="error-banner">{speechError}</div> : null}
      {speechNotice ? (
        <div className="muted-note" data-testid="briefing-speech-notice">
          {speechNotice}
        </div>
      ) : null}

      {!briefing && !loading ? (
        <p className="muted-note">
          Click Generate Daily Briefing to synthesize today&apos;s calendar events, priority tasks,
          local workstation health, and Temu Borg status.
        </p>
      ) : null}

      {briefing ? (
        <>
          <div className="briefing-metrics-grid">
            <div className="briefing-stat">
              <span className="muted-note">Events Today</span>
              <strong>{briefing.summary.event_count}</strong>
            </div>
            <div className="briefing-stat">
              <span className="muted-note">Due Today</span>
              <strong>{briefing.summary.due_today_count}</strong>
            </div>
            <div className="briefing-stat">
              <span className="muted-note">Overdue</span>
              <strong className={briefing.summary.overdue_count > 0 ? "text-danger" : ""}>
                {briefing.summary.overdue_count}
              </strong>
            </div>
            <div className="briefing-stat">
              <span className="muted-note">Homelab</span>
              <strong>{briefing.summary.homelab_status}</strong>
            </div>
            <div className="briefing-stat">
              <span className="muted-note">Temu Borg</span>
              <strong>{briefing.summary.temu_borg_status}</strong>
            </div>
            {briefing.email_triage?.enabled ? (
              <div className="briefing-stat">
                <span className="muted-note">Unread Email</span>
                <strong>
                  {briefing.summary.email_unread_count ?? 0}
                  {briefing.email_triage.high_priority_count
                    ? ` (${briefing.email_triage.high_priority_count} urgent)`
                    : ""}
                </strong>
              </div>
            ) : null}
          </div>

          <p className="briefing-summary-text" data-testid="briefing-speech-summary">
            {briefing.speech_text}
          </p>
        </>
      ) : null}

      {ttsPreview ? (
        <div className="tts-preview-card" data-testid="briefing-tts-preview">
          <div className="card-header">
            <strong>Kayock Voice Consent Preview ({ttsPreview.engine})</strong>
            <button
              type="button"
              className="icon-btn"
              aria-label="Dismiss speech preview"
              onClick={() => setTtsPreview(null)}
            >
              <X size={12} />
            </button>
          </div>
          <p className="muted-note">{ttsPreview.text}</p>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={speaking || killSwitch}
              onClick={() => void handleConfirmPlay()}
              data-testid="briefing-tts-confirm-btn"
            >
              <Play size={12} aria-hidden="true" />
              <span>Confirm &amp; Speak</span>
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setTtsPreview(null)}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
});

DailyBriefingCard.displayName = "DailyBriefingCard";
