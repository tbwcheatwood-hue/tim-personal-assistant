import React, { useCallback, useEffect, useRef, useState } from "react";
import { bridgeApi } from "./api";
import { ApprovalQueue } from "./components/ApprovalQueue";
import { ChatView } from "./components/ChatView";
import { ObservabilityView } from "./components/ObservabilityView";
import { SafetyBar } from "./components/SafetyBar";
import { SettingsView } from "./components/SettingsView";
import type {
  ActionApproval,
  AllowlistNodeEntry,
  AllowlistServiceEntry,
  BridgeLifecycleEvent,
  BridgeStatus,
  ChatMessage,
  ChatStreamEvent,
  HomelabAllowlistResponse,
  MemoryProposal,
  ModelsResponse,
  ProviderId,
  SafetyState,
  SecretStatus,
  SettingsResponse,
  ShortcutStatus,
  UserSettings,
  VoiceInputDevice,
  VoiceStatus,
  VoiceTTSPreview
} from "./types";

type ActiveTab = "chat" | "approvals" | "observability" | "settings";

export const App: React.FC = () => {
  const [tab, setTab] = useState<ActiveTab>("chat");
  const [lifecycle, setLifecycle] = useState<BridgeLifecycleEvent>({
    state: "restarting",
    detail: "Connecting to local bridge...",
    restarts: 0
  });
  const [status, setStatus] = useState<BridgeStatus | null>(null);
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [safety, setSafety] = useState<SafetyState>({
    read_only_mode: true,
    actions_enabled: false,
    kill_switch: false
  });
  const [proposals, setProposals] = useState<MemoryProposal[]>([]);
  const [actions, setActions] = useState<ActionApproval[]>([]);
  const [provider, setProvider] = useState<ProviderId>("gemini");
  const [model, setModel] = useState<string>("gemini-4-hydrogen");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [safetyBusy, setSafetyBusy] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatus | null>(null);
  const [recording, setRecording] = useState(false);
  const [ttsPreview, setTtsPreview] = useState<VoiceTTSPreview | null>(null);
  const [settingsData, setSettingsData] = useState<SettingsResponse | null>(null);
  const [geminiKeyStatus, setGeminiKeyStatus] = useState<SecretStatus | null>(null);
  const [temuKeyStatus, setTemuKeyStatus] = useState<SecretStatus | null>(null);
  const [allowlist, setAllowlist] = useState<HomelabAllowlistResponse | null>(null);
  const [voiceDevices, setVoiceDevices] = useState<VoiceInputDevice[]>([]);
  const [shortcutStatus, setShortcutStatus] = useState<ShortcutStatus | null>(null);

  const pollInFlight = useRef(false);
  const activeReqRef = useRef<string | null>(null);

  const refreshQueue = useCallback(async () => {
    try {
      const [memRes, actRes] = await Promise.all([
        bridgeApi.getMemoryProposals("pending"),
        bridgeApi.getActionApprovals("all")
      ]);
      setProposals(memRes.proposals);
      setActions(actRes.approvals);
    } catch {
      // Handled by status poller lifecycle state.
    }
  }, []);

  const refreshStatus = useCallback(async () => {
    if (pollInFlight.current) return;
    pollInFlight.current = true;
    try {
      const [st, sf] = await Promise.all([
        bridgeApi.getStatus(),
        bridgeApi.getSafetyState()
      ]);
      setStatus(st);
      setSafety(sf);
      setLifecycle((prev) =>
        prev.state === "connected" ? prev : { state: "connected", detail: null, restarts: 0 }
      );
      setErrorBanner(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setLifecycle((prev) => ({ ...prev, state: "disconnected", detail: msg }));
    } finally {
      pollInFlight.current = false;
    }
  }, []);

  const refreshModels = useCallback(async () => {
    try {
      const res = await bridgeApi.getModels();
      setModels(res);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  }, []);

  const refreshVoice = useCallback(async () => {
    try {
      const vs = await bridgeApi.getVoiceStatus();
      setVoiceStatus(vs);
      setRecording(Boolean(vs.recording));
    } catch {
      // Optional voice status check.
    }
  }, []);

  const refreshSettings = useCallback(async () => {
    try {
      const [cfgRes, gKey, tKey, allowRes, devRes] = await Promise.all([
        bridgeApi.getSettings(),
        bridgeApi.getApiKeyStatus("gemini_api_key").catch(() => null),
        bridgeApi.getApiKeyStatus("temu_borg_api_key").catch(() => null),
        bridgeApi.getHomelabAllowlist().catch(() => null),
        bridgeApi.getVoiceDevices().catch(() => null)
      ]);
      setSettingsData(cfgRes);
      setGeminiKeyStatus(gKey ?? cfgRes.secrets.gemini);
      setTemuKeyStatus(tKey ?? cfgRes.secrets.temu_borg);
      if (allowRes) setAllowlist(allowRes);
      if (devRes) setVoiceDevices(devRes.devices);
      setProvider(cfgRes.settings.default_provider);
      setModel(cfgRes.settings.default_gemini_model);
    } catch {
      // Optional initial settings check.
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
    void refreshModels();
    void refreshQueue();
    void refreshVoice();
    void refreshSettings();
    const id = window.setInterval(() => {
      void refreshStatus();
    }, 5000);
    return () => window.clearInterval(id);
  }, [refreshModels, refreshQueue, refreshSettings, refreshStatus, refreshVoice]);

  useEffect(() => {
    let disposed = false;
    let unlistenChat: (() => void) | undefined;
    let unlistenLife: (() => void) | undefined;

    void bridgeApi
      .onChatEvent((ev: ChatStreamEvent) => {
        if (ev.session_id) {
          setSessionId(ev.session_id);
        }
        if (ev.type === "approval_queued") {
          void refreshQueue();
          void refreshStatus();
        }
        setMessages((prev) =>
          prev.map((m) => {
            if (m.id !== ev.request_id) return m;
            if (ev.type === "text_delta" && ev.text) {
              return { ...m, content: m.content + ev.text };
            }
            if (ev.type === "tool_call" && ev.call_id && ev.name) {
              return {
                ...m,
                tools: [
                  ...m.tools,
                  {
                    call_id: ev.call_id,
                    name: ev.name,
                    arguments: ev.arguments ?? {}
                  }
                ]
              };
            }
            if (ev.type === "tool_result" && ev.call_id) {
              return {
                ...m,
                tools: m.tools.map((t) =>
                  t.call_id === ev.call_id
                    ? { ...t, result: ev.result, untrusted_data: ev.untrusted_data }
                    : t
                )
              };
            }
            if (ev.type === "error") {
              return { ...m, error: ev.error ?? "Unknown stream error", streaming: false };
            }
            if (ev.type === "done") {
              return { ...m, streaming: false };
            }
            return m;
          })
        );
        if (ev.type === "done" || ev.type === "error") {
          activeReqRef.current = null;
          setStreaming(false);
        }
      })
      .then((fn) => {
        if (disposed) {
          fn();
        } else {
          unlistenChat = fn;
        }
      });

    void bridgeApi
      .onLifecycleEvent((ev) => {
        setLifecycle(ev);
        if (ev.state === "connected") {
          void refreshStatus();
          void refreshModels();
          void refreshQueue();
        }
      })
      .then((fn) => {
        if (disposed) {
          fn();
        } else {
          unlistenLife = fn;
        }
      });

    return () => {
      disposed = true;
      unlistenChat?.();
      unlistenLife?.();
    };
  }, [refreshModels, refreshQueue, refreshStatus]);

  const handleSend = async (text: string) => {
    const reqId = `req_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`;
    activeReqRef.current = reqId;
    setStreaming(true);
    setErrorBanner(null);

    const userMsg: ChatMessage = {
      id: `usr_${reqId}`,
      role: "user",
      content: text,
      tools: []
    };
    const assistantMsg: ChatMessage = {
      id: reqId,
      role: "assistant",
      content: "",
      provider,
      model,
      tools: [],
      streaming: true
    };
    setMessages((prev) => [...prev, userMsg, assistantMsg]);

    try {
      await bridgeApi.sendChatMessage({
        requestId: reqId,
        provider,
        model,
        message: text,
        sessionId
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setMessages((prev) =>
        prev.map((m) => (m.id === reqId ? { ...m, error: msg, streaming: false } : m))
      );
      setStreaming(false);
    }
  };

  const handleToggleReadOnly = async () => {
    setSafetyBusy(true);
    setErrorBanner(null);
    try {
      const nextReadOnly = !safety.read_only_mode;
      const updated = await bridgeApi.updateSafetyState({
        readOnlyMode: nextReadOnly,
        actionsEnabled: nextReadOnly ? false : safety.actions_enabled
      });
      setSafety(updated);
      await refreshStatus();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setSafetyBusy(false);
    }
  };

  const handleToggleActions = async () => {
    setSafetyBusy(true);
    setErrorBanner(null);
    try {
      const updated = await bridgeApi.updateSafetyState({
        actionsEnabled: !safety.actions_enabled
      });
      setSafety(updated);
      await refreshStatus();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setSafetyBusy(false);
    }
  };

  const handleToggleKillSwitch = async () => {
    setSafetyBusy(true);
    setErrorBanner(null);
    try {
      const updated = await bridgeApi.updateSafetyState({
        killSwitch: !safety.kill_switch
      });
      setSafety(updated);
      await refreshStatus();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setSafetyBusy(false);
    }
  };

  const handleRestart = async () => {
    setSafetyBusy(true);
    setErrorBanner(null);
    try {
      await bridgeApi.restartBridge();
      await Promise.all([refreshStatus(), refreshModels(), refreshQueue()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    } finally {
      setSafetyBusy(false);
    }
  };

  const handleDecideMemory = async (
    proposalId: string,
    decision: "approve" | "reject",
    note: string
  ) => {
    setErrorBanner(null);
    try {
      await bridgeApi.decideMemoryProposal({ proposalId, decision, decisionNote: note });
      await Promise.all([refreshQueue(), refreshStatus()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleApproveExecuteAction = async (approvalId: string) => {
    setErrorBanner(null);
    try {
      await bridgeApi.approveAndExecuteAction(approvalId);
      await Promise.all([refreshQueue(), refreshStatus()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleRejectAction = async (approvalId: string) => {
    setErrorBanner(null);
    try {
      await bridgeApi.rejectAction(approvalId);
      await Promise.all([refreshQueue(), refreshStatus()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCancelAction = async (approvalId: string, actorId: string) => {
    setErrorBanner(null);
    try {
      await bridgeApi.cancelAction(approvalId, actorId);
      await Promise.all([refreshQueue(), refreshStatus()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleToggleMic = async (autoSubmit: boolean): Promise<string | null> => {
    setErrorBanner(null);
    try {
      if (!recording) {
        await bridgeApi.voiceSttStart();
        setRecording(true);
        return null;
      }
      const res = await bridgeApi.voiceSttStop();
      setRecording(false);
      const text = (res.text || "").trim();
      if (!text) {
        return null;
      }
      if (autoSubmit) {
        await handleSend(text);
        return null;
      }
      return text;
    } catch (err) {
      setRecording(false);
      setErrorBanner(err instanceof Error ? err.message : String(err));
      return null;
    }
  };

  const handlePreviewSpeech = async (text: string) => {
    setErrorBanner(null);
    try {
      const preview = await bridgeApi.voiceTtsPreview(text);
      setTtsPreview(preview);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handlePlayPreview = async (previewId: string) => {
    setErrorBanner(null);
    try {
      await bridgeApi.voiceTtsPlay(previewId, true);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleStopPlayback = async () => {
    setErrorBanner(null);
    try {
      await bridgeApi.voiceTtsStop(false);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleToggleMute = async () => {
    setErrorBanner(null);
    try {
      const nextMuted = !voiceStatus?.muted;
      const updated = await bridgeApi.updateVoiceSettings({ muted: nextMuted });
      setVoiceStatus((prev) =>
        prev
          ? { ...prev, muted: updated.muted, tts_consent: updated.tts_consent }
          : {
              service_id: "voice",
              status: "healthy",
              recording,
              muted: updated.muted,
              tts_consent: updated.tts_consent
            }
      );
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const handleToggleTtsConsent = async () => {
    setErrorBanner(null);
    try {
      const nextConsent = !voiceStatus?.tts_consent;
      const updated = await bridgeApi.updateVoiceSettings({ ttsConsent: nextConsent });
      setVoiceStatus((prev) =>
        prev
          ? { ...prev, muted: updated.muted, tts_consent: updated.tts_consent }
          : {
              service_id: "voice",
              status: "healthy",
              recording,
              muted: updated.muted,
              tts_consent: updated.tts_consent
            }
      );
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  };

  const pendingActionCount = actions.filter((a) => a.status === "pending" && !a.is_expired).length;
  const pendingTotal = proposals.length + pendingActionCount;

  const activeTheme = settingsData?.settings.theme ?? "dark-high-contrast";
  const activeFontScale = settingsData?.settings.font_scale ?? "normal";

  return (
    <div
      className="app-shell"
      data-theme={activeTheme}
      data-font-scale={activeFontScale}
    >
      <SafetyBar
        version={status?.version ?? "0.2.0"}
        lifecycle={lifecycle}
        safety={safety}
        busy={safetyBusy}
        onToggleReadOnly={() => void handleToggleReadOnly()}
        onToggleActions={() => void handleToggleActions()}
        onToggleKillSwitch={() => void handleToggleKillSwitch()}
        onRestart={() => void handleRestart()}
      />

      <div className="workspace-grid">
        <nav className="nav-rail" aria-label="Main navigation">
          <button
            type="button"
            className={`nav-btn ${tab === "chat" ? "active" : ""}`}
            onClick={() => setTab("chat")}
          >
            <span>Assistant Chat</span>
          </button>
          <button
            type="button"
            className={`nav-btn ${tab === "approvals" ? "active" : ""}`}
            onClick={() => {
              setTab("approvals");
              void refreshQueue();
            }}
          >
            <span>Approvals</span>
            <span className="badge badge-neutral" data-testid="pending-badge">
              {pendingTotal}
            </span>
          </button>
          <button
            type="button"
            className={`nav-btn ${tab === "observability" ? "active" : ""}`}
            onClick={() => {
              setTab("observability");
              void refreshStatus();
            }}
          >
            <span>Observability</span>
          </button>
          <button
            type="button"
            className={`nav-btn ${tab === "settings" ? "active" : ""}`}
            onClick={() => {
              setTab("settings");
              void refreshSettings();
            }}
          >
            <span>Settings</span>
          </button>
        </nav>

        <main className="main-pane">
          {errorBanner ? <div className="error-banner">{errorBanner}</div> : null}

          {tab === "chat" ? (
            <ChatView
              models={models}
              provider={provider}
              model={model}
              messages={messages}
              streaming={streaming}
              voiceStatus={voiceStatus}
              recording={recording}
              ttsPreview={ttsPreview}
              onSelectModel={(p, m) => {
                setProvider(p);
                setModel(m);
              }}
              onRefreshModels={() => void refreshModels()}
              onSend={(text) => void handleSend(text)}
              onNewSession={() => {
                setSessionId(null);
                setMessages([]);
              }}
              onToggleMic={(autoSubmit) => handleToggleMic(autoSubmit)}
              onPreviewSpeech={(text) => void handlePreviewSpeech(text)}
              onPlayPreview={(id) => void handlePlayPreview(id)}
              onDismissPreview={() => setTtsPreview(null)}
              onStopPlayback={() => void handleStopPlayback()}
              onToggleMute={() => void handleToggleMute()}
              onToggleTtsConsent={() => void handleToggleTtsConsent()}
              sttHotkey={settingsData?.settings.stt_hotkey}
            />
          ) : null}

          {tab === "approvals" ? (
            <ApprovalQueue
              proposals={proposals}
              actions={actions}
              safety={safety}
              onRefresh={() => void refreshQueue()}
              onDecideMemory={(id, dec, note) => void handleDecideMemory(id, dec, note)}
              onApproveExecuteAction={(id) => void handleApproveExecuteAction(id)}
              onRejectAction={(id) => void handleRejectAction(id)}
              onCancelAction={(id, actor) => void handleCancelAction(id, actor)}
            />
          ) : null}

          {tab === "observability" ? (
            <ObservabilityView status={status} onRefresh={() => void refreshStatus()} />
          ) : null}

          {tab === "settings" ? (
            <SettingsView
              settingsData={settingsData}
              safety={safety}
              geminiKeyStatus={geminiKeyStatus}
              temuKeyStatus={temuKeyStatus}
              allowlist={allowlist}
              voiceDevices={voiceDevices}
              shortcutStatus={shortcutStatus}
              onSaveSettings={async (patch: Partial<UserSettings>) => {
                const updated = await bridgeApi.updateSettings(patch);
                setSettingsData(updated);
                await Promise.all([refreshStatus(), refreshModels()]);
              }}
              onSaveApiKey={async (name, value) => {
                const sec = await bridgeApi.setApiKey(name, value);
                if (name === "gemini_api_key") setGeminiKeyStatus(sec);
                else setTemuKeyStatus(sec);
                await Promise.all([refreshModels(), refreshSettings()]);
              }}
              onClearApiKey={async (name) => {
                const sec = await bridgeApi.clearApiKey(name);
                if (name === "gemini_api_key") setGeminiKeyStatus(sec);
                else setTemuKeyStatus(sec);
                await Promise.all([refreshModels(), refreshSettings()]);
              }}
              onTestGeminiKey={(transientKey) => bridgeApi.testGeminiConnection(transientKey)}
              onSaveAllowlist={async (payload: {
                services: Record<string, AllowlistServiceEntry>;
                nodes: Record<string, AllowlistNodeEntry>;
              }) => {
                const res = await bridgeApi.saveHomelabAllowlist(payload);
                setAllowlist(res);
              }}
              onRefreshVoiceDevices={async () => {
                const res = await bridgeApi.getVoiceDevices();
                setVoiceDevices(res.devices);
              }}
              onToggleSafety={async (patch) => {
                const updated = await bridgeApi.updateSafetyState(patch);
                setSafety(updated);
                await refreshStatus();
              }}
              onCheckShortcut={async () => {
                const st = await bridgeApi.checkShortcutStatus();
                setShortcutStatus(st);
                return st;
              }}
              onCreateShortcut={(includeDesktop, overwrite) =>
                bridgeApi.createDesktopShortcut({ includeDesktop, overwrite })
              }
              onSetLaunchOnStartup={async (enabled) => {
                await bridgeApi.setLaunchOnStartup(enabled);
              }}
            />
          ) : null}
        </main>
      </div>
    </div>
  );
};
