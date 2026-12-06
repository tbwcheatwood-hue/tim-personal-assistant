import React, { useEffect, useState } from "react";
import { bridgeApi } from "../../api";
import type {
  AllowlistNodeEntry,
  AllowlistServiceEntry,
  HomelabAllowlistResponse
} from "../../types";
import { MechanicalSwitch } from "../MechanicalSwitch";
import type { SettingsDraftProps } from "./types";

const ADAPTER_LABELS: Record<string, string> = {
  "lm-studio": "LM Studio Local Inference",
  "temu-borg": "Temu Borg Swarm Gateway",
  homelab: "Local PC & Homelab Monitor",
  "calendar-tasks": "Offline Calendar & Tasks",
  voice: "Local Voice (STT & TTS)",
  "kayock-voice": "Kayock Voice TTS Engine",
  "email-triage": "Email Triage (Opt-in Read-Only + Drafts Only)"
};

interface AdaptersTabProps extends SettingsDraftProps {
  availableAdapters: string[];
  allowlist: HomelabAllowlistResponse | null;
  onSaveAllowlist: (payload: {
    services: Record<string, AllowlistServiceEntry>;
    nodes: Record<string, AllowlistNodeEntry>;
  }) => Promise<void>;
}

export const AdaptersTab: React.FC<AdaptersTabProps> = ({
  current,
  setDraft,
  busy,
  runAction,
  onSaveSettings,
  availableAdapters,
  allowlist,
  onSaveAllowlist
}) => {
  const [servicesDraft, setServicesDraft] = useState<Record<string, AllowlistServiceEntry>>(
    allowlist?.services ?? {}
  );
  const [nodesDraft, setNodesDraft] = useState<Record<string, AllowlistNodeEntry>>(
    allowlist?.nodes ?? {}
  );

  const [newSvcId, setNewSvcId] = useState("");
  const [newSvcKind, setNewSvcKind] = useState<"http_loopback" | "systemd" | "windows_service">(
    "http_loopback"
  );
  const [newSvcTarget, setNewSvcTarget] = useState("");
  const [newNodeId, setNewNodeId] = useState("");
  const [newNodeKind, setNewNodeKind] = useState<"http_health" | "tailscale">("http_health");
  const [newNodeTarget, setNewNodeTarget] = useState("");
  const [imapPassword, setImapPassword] = useState("");
  const [gmailToken, setGmailToken] = useState("");
  const [emailTestResult, setEmailTestResult] = useState<string | null>(null);

  useEffect(() => {
    if (allowlist) {
      setServicesDraft(allowlist.services);
      setNodesDraft(allowlist.nodes);
    }
  }, [allowlist]);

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

  return (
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

      {current ? (
        <div className="card" data-testid="email-triage-settings-card">
          <h3>Email Triage Adapter (Disabled by Default · Zero Send Path)</h3>
          <p className="muted-note">
            Reads inbox headers/snippets as <code>untrusted_data</code>. Creating drafts requires
            explicit human approval and writes to Drafts only — never sends mail.
          </p>
          <div className="settings-grid">
            <MechanicalSwitch
              label="Enable Opt-In Email Triage"
              description="Off by default"
              checked={current.email_triage_enabled ?? false}
              spread
              testId="setting-email-enabled"
              onChange={(next) => setDraft({ ...current, email_triage_enabled: next })}
            />
            <label className="settings-field">
              <span>Mail Backend</span>
              <select
                className="select-input"
                value={current.email_triage_provider ?? "imap"}
                onChange={(e) =>
                  setDraft({
                    ...current,
                    email_triage_provider: e.target.value === "gmail" ? "gmail" : "imap"
                  })
                }
              >
                <option value="imap">IMAP (App Password in OS Keyring)</option>
                <option value="gmail">Gmail REST API (Read-only + Drafts OAuth)</option>
              </select>
            </label>
            {(current.email_triage_provider ?? "imap") === "imap" ? (
              <>
                <label className="settings-field">
                  <span>IMAP Host</span>
                  <input
                    type="text"
                    className="text-input"
                    value={current.email_imap_host ?? ""}
                    onChange={(e) => setDraft({ ...current, email_imap_host: e.target.value })}
                    placeholder="imap.fastmail.com"
                  />
                </label>
                <label className="settings-field">
                  <span>IMAP Username</span>
                  <input
                    type="text"
                    className="text-input"
                    value={current.email_imap_username ?? ""}
                    onChange={(e) => setDraft({ ...current, email_imap_username: e.target.value })}
                    placeholder="tim@example.com"
                  />
                </label>
                <label className="settings-field">
                  <span>IMAP Password (OS Keyring)</span>
                  <div className="action-row">
                    <input
                      type="password"
                      className="text-input"
                      value={imapPassword}
                      onChange={(e) => setImapPassword(e.target.value)}
                      placeholder="Stored in OS Keyring only"
                      autoComplete="off"
                    />
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={busy || !imapPassword.trim()}
                      onClick={() =>
                        void runAction(async () => {
                          await bridgeApi.setApiKey("email_imap_password", imapPassword.trim());
                          setImapPassword("");
                        }, "IMAP password stored in OS keyring.")
                      }
                    >
                      Save Keyring Password
                    </button>
                  </div>
                </label>
              </>
            ) : (
              <>
                <label className="settings-field">
                  <span>Gmail Address</span>
                  <input
                    type="text"
                    className="text-input"
                    value={current.email_gmail_address ?? ""}
                    onChange={(e) => setDraft({ ...current, email_gmail_address: e.target.value })}
                    placeholder="tim@gmail.com"
                  />
                </label>
                <label className="settings-field">
                  <span>Gmail OAuth Token (OS Keyring)</span>
                  <div className="action-row">
                    <input
                      type="password"
                      className="text-input"
                      value={gmailToken}
                      onChange={(e) => setGmailToken(e.target.value)}
                      placeholder="OAuth Bearer token stored in OS Keyring"
                      autoComplete="off"
                    />
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={busy || !gmailToken.trim()}
                      onClick={() =>
                        void runAction(async () => {
                          await bridgeApi.setApiKey("email_gmail_oauth_token", gmailToken.trim());
                          setGmailToken("");
                        }, "Gmail OAuth token stored in OS keyring.")
                      }
                    >
                      Save Keyring Token
                    </button>
                  </div>
                </label>
              </>
            )}
            <div className="action-row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() =>
                  void runAction(async () => {
                    await onSaveSettings({
                      email_triage_enabled: current.email_triage_enabled ?? false,
                      email_triage_provider: current.email_triage_provider ?? "imap",
                      email_imap_host: current.email_imap_host ?? "",
                      email_imap_port: current.email_imap_port ?? 993,
                      email_imap_username: current.email_imap_username ?? "",
                      email_imap_use_ssl: current.email_imap_use_ssl ?? true,
                      email_gmail_address: current.email_gmail_address ?? ""
                    });
                  }, "Email Triage configuration saved.")
                }
              >
                Save Email Config
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() =>
                  void runAction(async () => {
                    const res = await bridgeApi.testEmailConnection();
                    setEmailTestResult(
                      `${String(res.status ?? "unknown")}${res.error ? `: ${String(res.error)}` : ""}`
                    );
                  })
                }
                data-testid="test-email-btn"
              >
                Test Mail Connection
              </button>
            </div>
            {emailTestResult ? (
              <p className="muted-note" data-testid="email-test-result">
                Mail status: <code>{emailTestResult}</code>
              </p>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
};
