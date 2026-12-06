import React, { useEffect, useState } from "react";
import {
  layoutStore,
  type ThemePreset,
  type UiScale,
  useLayoutSelector
} from "../stores/layoutStore";
import { KayockVoiceMenu } from "./KayockVoiceMenu";
import { MechanicalSwitch } from "./MechanicalSwitch";
import type {
  AllowlistNodeEntry,
  AllowlistServiceEntry,
  GeminiTestResult,
  HomelabAllowlistResponse,
  ProviderId,
  SafetyState,
  SecretStatus,
  SettingsResponse,
  ShortcutCreateResult,
  ShortcutStatus,
  UserSettings,
  VoiceInputDevice
} from "../types";

const GEMINI_MODEL_OPTIONS = [
  "gemini-4-hydrogen",
  "gemini-4-neon",
  "gemini-4-argon",
  "gemini-4-carbon",
  "gemini-3.5-flash-lite"
];

const ADAPTER_LABELS: Record<string, string> = {
  "lm-studio": "LM Studio Local Inference",
  "temu-borg": "Temu Borg Swarm Gateway",
  homelab: "Local PC & Homelab Monitor",
  "calendar-tasks": "Offline Calendar & Tasks",
  voice: "Local Voice (STT & TTS)",
  "kayock-voice": "Kayock Voice TTS Engine"
};

interface SettingsViewProps {
  settingsData: SettingsResponse | null;
  safety: SafetyState;
  geminiKeyStatus: SecretStatus | null;
  temuKeyStatus: SecretStatus | null;
  allowlist: HomelabAllowlistResponse | null;
  voiceDevices: VoiceInputDevice[];
  shortcutStatus: ShortcutStatus | null;
  onSaveSettings: (patch: Partial<UserSettings>) => Promise<void>;
  onSaveApiKey: (name: "gemini_api_key" | "temu_borg_api_key", value: string) => Promise<void>;
  onClearApiKey: (name: "gemini_api_key" | "temu_borg_api_key") => Promise<void>;
  onTestGeminiKey: (transientKey?: string) => Promise<GeminiTestResult>;
  onSaveAllowlist: (payload: {
    services: Record<string, AllowlistServiceEntry>;
    nodes: Record<string, AllowlistNodeEntry>;
  }) => Promise<void>;
  onRefreshVoiceDevices: () => Promise<void>;
  onToggleSafety: (patch: {
    readOnlyMode?: boolean;
    actionsEnabled?: boolean;
    killSwitch?: boolean;
  }) => Promise<void>;
  onCheckShortcut: () => Promise<ShortcutStatus>;
  onCreateShortcut: (includeDesktop: boolean, overwrite: boolean) => Promise<ShortcutCreateResult>;
  onSetLaunchOnStartup: (enabled: boolean) => Promise<void>;
}

export const SettingsView: React.FC<SettingsViewProps> = ({
  settingsData,
  safety,
  geminiKeyStatus,
  temuKeyStatus,
  allowlist,
  voiceDevices,
  shortcutStatus,
  onSaveSettings,
  onSaveApiKey,
  onClearApiKey,
  onTestGeminiKey,
  onSaveAllowlist,
  onRefreshVoiceDevices,
  onToggleSafety,
  onCheckShortcut,
  onCreateShortcut,
  onSetLaunchOnStartup
}) => {
  const section = useLayoutSelector((s) => s.settingsSection);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // API & Models state (secret inputs are transient only and cleared on save/clear)
  const [geminiInput, setGeminiInput] = useState("");
  const [showGeminiKey, setShowGeminiKey] = useState(false);
  const [geminiTestResult, setGeminiTestResult] = useState<GeminiTestResult | null>(null);
  const [temuInput, setTemuInput] = useState("");
  const [showTemuKey, setShowTemuKey] = useState(false);

  const [draft, setDraft] = useState<UserSettings | null>(settingsData?.settings ?? null);
  const [servicesDraft, setServicesDraft] = useState<Record<string, AllowlistServiceEntry>>(
    allowlist?.services ?? {}
  );
  const [nodesDraft, setNodesDraft] = useState<Record<string, AllowlistNodeEntry>>(
    allowlist?.nodes ?? {}
  );

  // New allowlist item form
  const [newSvcId, setNewSvcId] = useState("");
  const [newSvcKind, setNewSvcKind] = useState<"http_loopback" | "systemd" | "windows_service">(
    "http_loopback"
  );
  const [newSvcTarget, setNewSvcTarget] = useState("");
  const [newNodeId, setNewNodeId] = useState("");
  const [newNodeKind, setNewNodeKind] = useState<"http_health" | "tailscale">("http_health");
  const [newNodeTarget, setNewNodeTarget] = useState("");

  // Shortcut confirmation state
  const [includeDesktopShortcut, setIncludeDesktopShortcut] = useState(true);
  const [confirmOverwritePaths, setConfirmOverwritePaths] = useState<string[] | null>(null);

  useEffect(() => {
    if (settingsData?.settings) {
      setDraft(settingsData.settings);
    }
  }, [settingsData]);

  useEffect(() => {
    if (allowlist) {
      setServicesDraft(allowlist.services);
      setNodesDraft(allowlist.nodes);
    }
  }, [allowlist]);

  const current = draft;
  const availableAdapters = settingsData?.available_adapters ?? [
    "lm-studio",
    "temu-borg",
    "homelab",
    "calendar-tasks",
    "voice"
  ];

  const runAction = async (fn: () => Promise<void>, okMessage?: string) => {
    setBusy(true);
    setErrorMsg(null);
    setNotice(null);
    try {
      await fn();
      if (okMessage) setNotice(okMessage);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleToggleAdapter = (adapterId: string) => {
    if (!current) return;
    const isDisabled = current.disabled_adapters.includes(adapterId);
    const next = isDisabled
      ? current.disabled_adapters.filter((a) => a !== adapterId)
      : [...current.disabled_adapters, adapterId].sort();
    setDraft({ ...current, disabled_adapters: next });
  };

  const handleAddService = () => {
    const id = newSvcId.trim();
    const target = newSvcTarget.trim();
    if (!id || !target) return;
    const entry: AllowlistServiceEntry =
      newSvcKind === "http_loopback"
        ? { kind: "http_loopback", health_url: target, allow_restart: false }
        : { kind: newSvcKind, unit_name: target, systemd_scope: "user", allow_restart: false };
    setServicesDraft((prev) => ({ ...prev, [id]: entry }));
    setNewSvcId("");
    setNewSvcTarget("");
  };

  const handleAddNode = () => {
    const id = newNodeId.trim();
    const target = newNodeTarget.trim();
    if (!id || !target) return;
    const entry: AllowlistNodeEntry =
      newNodeKind === "http_health"
        ? { kind: "http_health", health_url: target }
        : { kind: "tailscale", tailscale_name: target };
    setNodesDraft((prev) => ({ ...prev, [id]: entry }));
    setNewNodeId("");
    setNewNodeTarget("");
  };

  const handleShortcutClick = async () => {
    await runAction(async () => {
      const res = await onCreateShortcut(includeDesktopShortcut, false);
      if (res.needs_confirmation) {
        setConfirmOverwritePaths(res.existing_paths);
        return;
      }
      setConfirmOverwritePaths(null);
      setNotice(res.message);
      await onCheckShortcut();
    });
  };

  const handleConfirmShortcutOverwrite = async () => {
    await runAction(async () => {
      const res = await onCreateShortcut(includeDesktopShortcut, true);
      setConfirmOverwritePaths(null);
      setNotice(res.message);
      await onCheckShortcut();
    });
  };

  return (
    <section data-testid="settings-view">
      <div className="card">
        <div className="card-header">
          <h2>Assistant Settings &amp; Secure Credentials</h2>
          <span className="badge badge-neutral">
            OS Keyring / 0600 Storage (Never in repo or localStorage)
          </span>
        </div>

        <div className="settings-subnav" role="tablist" aria-label="Settings sections">
          {(
            [
              ["api", "API & Models"],
              ["adapters", "Adapters & Homelab"],
              ["security", "Security & Approvals"],
              ["voice", "Voice & Audio"],
              ["kayock-voice", "Kayock Voice"],
              ["system", "Appearance & System"]
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={section === id}
              className={`btn ${section === id ? "btn-primary" : ""}`}
              onClick={() => layoutStore.setSettingsSection(id)}
              data-testid={`settings-subtab-${id}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {errorMsg ? <div className="error-banner">{errorMsg}</div> : null}
      {notice ? (
        <div className="card" data-testid="settings-notice">
          <span className="badge badge-live">Saved</span> <span>{notice}</span>
        </div>
      ) : null}

      {section === "api" ? (
        <div className="card" data-testid="settings-section-api">
          <h3>Gemini API Credentials</h3>
          <p className="muted-note">
            Status:{" "}
            <strong>{geminiKeyStatus?.configured ? "Configured" : "Not configured"}</strong>{" "}
            {geminiKeyStatus?.source ? <code>({geminiKeyStatus.source})</code> : null}{" "}
            {geminiKeyStatus?.masked_hint ? <code>{geminiKeyStatus.masked_hint}</code> : null}
          </p>
          <div className="action-row">
            <input
              type={showGeminiKey ? "text" : "password"}
              className="text-input settings-wide-input"
              placeholder="Enter Gemini API key (stored securely in OS keyring)"
              value={geminiInput}
              onChange={(e) => setGeminiInput(e.target.value)}
              autoComplete="off"
              data-testid="gemini-api-key-input"
            />
            <button
              type="button"
              className="btn"
              onClick={() => setShowGeminiKey((v) => !v)}
              data-testid="toggle-gemini-key-vis"
            >
              {showGeminiKey ? "Hide" : "Show"}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !geminiInput.trim()}
              onClick={() =>
                void runAction(async () => {
                  const val = geminiInput.trim();
                  await onSaveApiKey("gemini_api_key", val);
                  setGeminiInput("");
                }, "Gemini API key saved securely.")
              }
              data-testid="save-gemini-key-btn"
            >
              Save Key
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  const res = await onTestGeminiKey(geminiInput.trim() || undefined);
                  setGeminiTestResult(res);
                })
              }
              data-testid="test-gemini-key-btn"
            >
              Test Connection
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  await onClearApiKey("gemini_api_key");
                  setGeminiInput("");
                  setGeminiTestResult(null);
                }, "Gemini API key cleared.")
              }
              data-testid="clear-gemini-key-btn"
            >
              Clear / Rotate Key
            </button>
          </div>
          {geminiTestResult ? (
            <p className="muted-note" data-testid="gemini-test-result">
              Connection Test:{" "}
              <span className={`badge ${geminiTestResult.ok ? "badge-live" : "badge-unavailable"}`}>
                {geminiTestResult.status}
              </span>{" "}
              ({geminiTestResult.latency_ms} ms)
              {geminiTestResult.error ? ` — ${geminiTestResult.error}` : ""}
            </p>
          ) : null}

          <hr className="settings-divider" />

          <h3>Temu Borg API Key (Optional)</h3>
          <p className="muted-note">
            Status:{" "}
            <strong>{temuKeyStatus?.configured ? "Configured" : "Not configured"}</strong>{" "}
            {temuKeyStatus?.source ? <code>({temuKeyStatus.source})</code> : null}{" "}
            {temuKeyStatus?.masked_hint ? <code>{temuKeyStatus.masked_hint}</code> : null}
          </p>
          <div className="action-row">
            <input
              type={showTemuKey ? "text" : "password"}
              className="text-input settings-wide-input"
              placeholder="Optional Bearer token for Temu Borg /v1/models and /orchestrator/*"
              value={temuInput}
              onChange={(e) => setTemuInput(e.target.value)}
              autoComplete="off"
              data-testid="temu-api-key-input"
            />
            <button
              type="button"
              className="btn"
              onClick={() => setShowTemuKey((v) => !v)}
            >
              {showTemuKey ? "Hide" : "Show"}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !temuInput.trim()}
              onClick={() =>
                void runAction(async () => {
                  const val = temuInput.trim();
                  await onSaveApiKey("temu_borg_api_key", val);
                  setTemuInput("");
                }, "Temu Borg API key saved securely.")
              }
            >
              Save Key
            </button>
            <button
              type="button"
              className="btn btn-danger"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  await onClearApiKey("temu_borg_api_key");
                  setTemuInput("");
                }, "Temu Borg API key cleared.")
              }
            >
              Clear Key
            </button>
          </div>

          <hr className="settings-divider" />

          <h3>Model &amp; Endpoint Routing</h3>
          {current ? (
            <div className="settings-grid">
              <label className="settings-field">
                <span>Default Provider</span>
                <select
                  className="select-input"
                  value={current.default_provider}
                  onChange={(e) =>
                    setDraft({ ...current, default_provider: e.target.value as ProviderId })
                  }
                  data-testid="setting-default-provider"
                >
                  <option value="gemini">Gemini API</option>
                  <option value="lm-studio">LM Studio Local</option>
                  <option value="temu-borg">Temu Borg Swarm</option>
                </select>
              </label>
              <label className="settings-field">
                <span>Default Gemini Model</span>
                <select
                  className="select-input"
                  value={current.default_gemini_model}
                  onChange={(e) => setDraft({ ...current, default_gemini_model: e.target.value })}
                  data-testid="setting-gemini-model"
                >
                  {GEMINI_MODEL_OPTIONS.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </label>
              <label className="settings-field">
                <span>LM Studio Base URL (Loopback only)</span>
                <input
                  type="text"
                  className="text-input"
                  value={current.lm_studio_base_url}
                  onChange={(e) => setDraft({ ...current, lm_studio_base_url: e.target.value })}
                  data-testid="setting-lm-url"
                />
              </label>
              <label className="settings-field">
                <span>Temu Borg Base URL (Local / Allowlisted LAN)</span>
                <input
                  type="text"
                  className="text-input"
                  value={current.temu_borg_base_url}
                  onChange={(e) => setDraft({ ...current, temu_borg_base_url: e.target.value })}
                  data-testid="setting-temu-url"
                />
              </label>
              <div className="action-row">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() =>
                    void runAction(async () => {
                      await onSaveSettings({
                        default_provider: current.default_provider,
                        default_gemini_model: current.default_gemini_model,
                        lm_studio_base_url: current.lm_studio_base_url,
                        temu_borg_base_url: current.temu_borg_base_url
                      });
                    }, "Model and endpoint routing updated.")
                  }
                  data-testid="save-api-settings-btn"
                >
                  Save Routing Settings
                </button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {section === "adapters" ? (
        <div data-testid="settings-section-adapters">
          <div className="card">
            <h3>Service Adapters</h3>
            {current ? (
              <>
                <div className="settings-toggle-list">
                  {availableAdapters.map((aid) => {
                    const enabled = !current.disabled_adapters.includes(aid);
                    return (
                      <MechanicalSwitch
                        key={aid}
                        label={`${ADAPTER_LABELS[aid] ?? aid} (${aid})`}
                        description={enabled ? "Enabled" : "Disabled"}
                        checked={enabled}
                        spread
                        variant="accent"
                        testId={`adapter-toggle-${aid}`}
                        onChange={() => handleToggleAdapter(aid)}
                      />
                    );
                  })}
                </div>
                <div className="action-row">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy}
                    onClick={() =>
                      void runAction(async () => {
                        await onSaveSettings({ disabled_adapters: current.disabled_adapters });
                      }, "Adapter states updated.")
                    }
                    data-testid="save-adapters-btn"
                  >
                    Apply Adapter States
                  </button>
                </div>
              </>
            ) : null}
          </div>

          <div className="card">
            <h3>Homelab Allowlist Manager</h3>
            <p className="muted-note">
              Allowlist file: <code>{allowlist?.path ?? "Not saved yet"}</code> | Pinned scripts
              preserved read-only: <code>{allowlist?.maintenance_scripts_count ?? 0}</code>
            </p>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Service ID</th>
                  <th>Kind</th>
                  <th>Target</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(servicesDraft).map(([id, spec]) => (
                  <tr key={id}>
                    <td>
                      <code>{id}</code>
                    </td>
                    <td>{spec.kind}</td>
                    <td>
                      <code>{spec.health_url ?? spec.unit_name ?? "-"}</code>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-danger"
                        onClick={() =>
                          setServicesDraft((prev) => {
                            const copy = { ...prev };
                            delete copy[id];
                            return copy;
                          })
                        }
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="action-row">
              <input
                type="text"
                className="text-input"
                placeholder="service-id"
                value={newSvcId}
                onChange={(e) => setNewSvcId(e.target.value)}
              />
              <select
                className="select-input"
                value={newSvcKind}
                onChange={(e) =>
                  setNewSvcKind(
                    e.target.value as "http_loopback" | "systemd" | "windows_service"
                  )
                }
              >
                <option value="http_loopback">http_loopback</option>
                <option value="systemd">systemd</option>
                <option value="windows_service">windows_service</option>
              </select>
              <input
                type="text"
                className="text-input"
                placeholder="http://127.0.0.1:8080/health or unit.service"
                value={newSvcTarget}
                onChange={(e) => setNewSvcTarget(e.target.value)}
              />
              <button type="button" className="btn" onClick={handleAddService}>
                Add Service
              </button>
            </div>

            <table className="data-table">
              <thead>
                <tr>
                  <th>Node ID</th>
                  <th>Kind</th>
                  <th>Target</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(nodesDraft).map(([id, spec]) => (
                  <tr key={id}>
                    <td>
                      <code>{id}</code>
                    </td>
                    <td>{spec.kind}</td>
                    <td>
                      <code>{spec.health_url ?? spec.tailscale_name ?? "-"}</code>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-danger"
                        onClick={() =>
                          setNodesDraft((prev) => {
                            const copy = { ...prev };
                            delete copy[id];
                            return copy;
                          })
                        }
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="action-row">
              <input
                type="text"
                className="text-input"
                placeholder="node-id"
                value={newNodeId}
                onChange={(e) => setNewNodeId(e.target.value)}
              />
              <select
                className="select-input"
                value={newNodeKind}
                onChange={(e) => setNewNodeKind(e.target.value as "http_health" | "tailscale")}
              >
                <option value="http_health">http_health</option>
                <option value="tailscale">tailscale</option>
              </select>
              <input
                type="text"
                className="text-input"
                placeholder="http://192.168.1.10:8080/health or tailscale-host"
                value={newNodeTarget}
                onChange={(e) => setNewNodeTarget(e.target.value)}
              />
              <button type="button" className="btn" onClick={handleAddNode}>
                Add Node
              </button>
            </div>
            <div className="action-row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() =>
                  void runAction(async () => {
                    await onSaveAllowlist({ services: servicesDraft, nodes: nodesDraft });
                  }, "Homelab allowlist saved.")
                }
                data-testid="save-allowlist-btn"
              >
                Save Allowlist
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {section === "security" ? (
        <div className="card" data-testid="settings-section-security">
          <h3>Runtime Security Boundaries</h3>
          <div className="settings-toggle-list">
            <MechanicalSwitch
              label={`Read-Only Mode (${safety.read_only_mode ? "ON" : "OFF"})`}
              description="Blocks all state-changing tool proposals and actions"
              checked={safety.read_only_mode}
              spread
              variant="accent"
              onChange={() =>
                void runAction(async () => {
                  await onToggleSafety({ readOnlyMode: !safety.read_only_mode });
                })
              }
            />
            <MechanicalSwitch
              label={`Controlled Actions (${safety.actions_enabled ? "ENABLED" : "DISABLED"})`}
              description="Requires Read-Only Mode OFF plus explicit operator approval per action"
              checked={safety.actions_enabled}
              spread
              onChange={() =>
                void runAction(async () => {
                  await onToggleSafety({ actionsEnabled: !safety.actions_enabled });
                })
              }
            />
            <MechanicalSwitch
              label={`Kill Switch (${safety.kill_switch ? "ENGAGED" : "Ready"})`}
              description="Immediately halts assistant execution and controlled actions"
              checked={safety.kill_switch}
              spread
              variant="danger"
              onChange={() =>
                void runAction(async () => {
                  await onToggleSafety({ killSwitch: !safety.kill_switch });
                })
              }
            />
          </div>

          <hr className="settings-divider" />

          <h3>Approval Expiry &amp; Audit Retention</h3>
          {current ? (
            <div className="settings-grid">
              <label className="settings-field">
                <span>Approval Timeout (seconds, 30–600)</span>
                <input
                  type="number"
                  min={30}
                  max={600}
                  className="text-input"
                  value={current.approval_ttl_seconds}
                  onChange={(e) =>
                    setDraft({
                      ...current,
                      approval_ttl_seconds: Number(e.target.value) || 120
                    })
                  }
                  data-testid="setting-approval-ttl"
                />
              </label>
              <label className="settings-field">
                <span>Audit Log Retention (days, 1–365)</span>
                <input
                  type="number"
                  min={1}
                  max={365}
                  className="text-input"
                  value={current.audit_retention_days}
                  onChange={(e) =>
                    setDraft({
                      ...current,
                      audit_retention_days: Number(e.target.value) || 30
                    })
                  }
                />
              </label>
              <label className="settings-field">
                <span>Dashboard Audit Buffer Size (50–5000)</span>
                <input
                  type="number"
                  min={50}
                  max={5000}
                  className="text-input"
                  value={current.audit_max_events}
                  onChange={(e) =>
                    setDraft({
                      ...current,
                      audit_max_events: Number(e.target.value) || 200
                    })
                  }
                />
              </label>
              <div className="action-row">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() =>
                    void runAction(async () => {
                      await onSaveSettings({
                        approval_ttl_seconds: current.approval_ttl_seconds,
                        audit_retention_days: current.audit_retention_days,
                        audit_max_events: current.audit_max_events
                      });
                    }, "Approval & audit settings saved.")
                  }
                  data-testid="save-security-settings-btn"
                >
                  Save Security Settings
                </button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {section === "voice" ? (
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
      ) : null}

      {section === "kayock-voice" ? (
        <KayockVoiceMenu
          settings={current}
          busy={busy}
          onSaveSettings={onSaveSettings}
          onRefreshDevices={onRefreshVoiceDevices}
        />
      ) : null}

      {section === "system" ? (
        <SystemAppearanceSection
          current={current}
          busy={busy}
          shortcutStatus={shortcutStatus}
          includeDesktopShortcut={includeDesktopShortcut}
          confirmOverwritePaths={confirmOverwritePaths}
          setDraft={setDraft}
          setIncludeDesktopShortcut={setIncludeDesktopShortcut}
          setConfirmOverwritePaths={setConfirmOverwritePaths}
          runAction={runAction}
          onSaveSettings={onSaveSettings}
          onSetLaunchOnStartup={onSetLaunchOnStartup}
          onCheckShortcut={onCheckShortcut}
          handleShortcutClick={handleShortcutClick}
          handleConfirmShortcutOverwrite={handleConfirmShortcutOverwrite}
        />
      ) : null}
    </section>
  );
};


interface SystemAppearanceSectionProps {
  current: UserSettings | null;
  busy: boolean;
  shortcutStatus: ShortcutStatus | null;
  includeDesktopShortcut: boolean;
  confirmOverwritePaths: string[] | null;
  setDraft: React.Dispatch<React.SetStateAction<UserSettings | null>>;
  setIncludeDesktopShortcut: React.Dispatch<React.SetStateAction<boolean>>;
  setConfirmOverwritePaths: React.Dispatch<React.SetStateAction<string[] | null>>;
  runAction: (fn: () => Promise<void>, okMessage?: string) => Promise<void>;
  onSaveSettings: (patch: Partial<UserSettings>) => Promise<void>;
  onSetLaunchOnStartup: (enabled: boolean) => Promise<void>;
  onCheckShortcut: () => Promise<ShortcutStatus>;
  handleShortcutClick: () => Promise<void>;
  handleConfirmShortcutOverwrite: () => Promise<void>;
}

const THEME_OPTIONS: Array<{ id: ThemePreset; title: string; subtitle: string }> = [
  {
    id: "lavender-olive-copper",
    title: "Lavender-Olive & Copper",
    subtitle: "#0B0C0E canvas, #B8A1E3 lavender, #7D8E5A olive, #C87D55 focus"
  },
  {
    id: "copper-slate",
    title: "Copper-Slate",
    subtitle: "Slate-black canvas, steel surfaces, warm copper primary, amber/teal"
  },
  {
    id: "high-contrast-mono",
    title: "High-Contrast Mono",
    subtitle: "Pure black/white surfaces with stark semantic status colors"
  }
];

const SCALE_OPTIONS: UiScale[] = [90, 100, 115, 130];

const SystemAppearanceSection: React.FC<SystemAppearanceSectionProps> = ({
  current,
  busy,
  shortcutStatus,
  includeDesktopShortcut,
  confirmOverwritePaths,
  setDraft,
  setIncludeDesktopShortcut,
  setConfirmOverwritePaths,
  runAction,
  onSaveSettings,
  onSetLaunchOnStartup,
  onCheckShortcut,
  handleShortcutClick,
  handleConfirmShortcutOverwrite
}) => {
  const theme = useLayoutSelector((s) => s.theme);
  const uiScale = useLayoutSelector((s) => s.uiScale);
  const customTitlebar = useLayoutSelector((s) => s.customTitlebar);

  return (
    <div className="card" data-testid="settings-section-system">
      <h3>Workstation Theme &amp; UI Scale</h3>
      <div className="theme-preset-grid">
        {THEME_OPTIONS.map((opt) => (
          <button
            key={opt.id}
            type="button"
            className={`theme-preset-btn ${theme === opt.id ? "active" : ""}`}
            data-testid={`theme-btn-${opt.id}`}
            onClick={() => layoutStore.setTheme(opt.id)}
          >
            <strong>{opt.title}</strong>
            <span className="muted-note">{opt.subtitle}</span>
          </button>
        ))}
      </div>

      <div className="settings-grid">
        <label className="settings-field">
          <span>Active Theme Preset</span>
          <select
            className="select-input"
            value={theme}
            data-testid="theme-preset-select"
            onChange={(e) => layoutStore.setTheme(e.target.value as ThemePreset)}
          >
            {THEME_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.title}
              </option>
            ))}
          </select>
        </label>

        <div className="settings-field">
          <span>UI Scale ({uiScale}%)</span>
          <div className="scale-segment">
            {SCALE_OPTIONS.map((scale) => (
              <button
                key={scale}
                type="button"
                className={`btn btn-sm ${uiScale === scale ? "btn-primary" : ""}`}
                data-testid={`ui-scale-${scale}`}
                onClick={() => layoutStore.setUiScale(scale)}
              >
                {scale}%
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="settings-toggle-list">
        <MechanicalSwitch
          label="Custom Frameless Titlebar"
          description="Disable to fall back to native OS window borders and titlebar"
          checked={customTitlebar}
          spread
          variant="accent"
          testId="toggle-custom-titlebar"
          onChange={(next) => layoutStore.setCustomTitlebar(next)}
        />
      </div>

      <div className="action-row">
        <button
          type="button"
          className="btn"
          data-testid="settings-reset-layout-btn"
          onClick={() => layoutStore.resetLayout()}
        >
          Reset Workspace Layout
        </button>
      </div>

      <hr className="settings-divider" />

      <h3>System Startup &amp; Bridge Preferences</h3>
      {current ? (
        <div className="settings-grid">
          <label className="settings-check-row">
            <input
              type="checkbox"
              checked={current.launch_on_startup}
              onChange={(e) =>
                setDraft({ ...current, launch_on_startup: e.target.checked })
              }
            />
            <span>Launch assistant automatically on desktop login</span>
          </label>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  await onSetLaunchOnStartup(current.launch_on_startup);
                  await onSaveSettings({
                    theme: current.theme,
                    font_scale: current.font_scale,
                    launch_on_startup: current.launch_on_startup
                  });
                }, "Appearance and startup preferences saved.")
              }
            >
              Save Appearance &amp; Startup
            </button>
          </div>
        </div>
      ) : null}

      <hr className="settings-divider" />

      <h3>Desktop Shortcut</h3>
      <p className="muted-note">
        App Menu: <code>{shortcutStatus?.app_menu_path ?? "Not checked"}</code> (
        {shortcutStatus?.app_menu_exists ? "exists" : "missing"})
        {shortcutStatus?.desktop_path ? (
          <>
            {" "}
            | Desktop: <code>{shortcutStatus.desktop_path}</code> (
            {shortcutStatus.desktop_exists ? "exists" : "missing"})
          </>
        ) : null}
      </p>
      <label className="settings-check-row">
        <input
          type="checkbox"
          checked={includeDesktopShortcut}
          onChange={(e) => setIncludeDesktopShortcut(e.target.checked)}
        />
        <span>Also place shortcut on Desktop</span>
      </label>
      <div className="action-row">
        <button
          type="button"
          className="btn"
          disabled={busy}
          onClick={() => void runAction(async () => void (await onCheckShortcut()))}
        >
          Check Shortcut Status
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => void handleShortcutClick()}
          data-testid="create-shortcut-btn"
        >
          Create / Repair Desktop Shortcut
        </button>
      </div>
      {confirmOverwritePaths && confirmOverwritePaths.length > 0 ? (
        <div className="error-banner" data-testid="shortcut-overwrite-confirm">
          <p>
            Existing shortcut(s) found at{" "}
            <code>{confirmOverwritePaths.join(", ")}</code>. Overwrite cleanly?
          </p>
          <div className="action-row">
            <button
              type="button"
              className="btn btn-danger"
              onClick={() => void handleConfirmShortcutOverwrite()}
              data-testid="confirm-overwrite-shortcut-btn"
            >
              Confirm Overwrite
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => setConfirmOverwritePaths(null)}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
};
