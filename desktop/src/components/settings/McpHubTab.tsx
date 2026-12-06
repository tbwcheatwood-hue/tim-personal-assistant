import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw, Server, ShieldAlert, Trash2 } from "lucide-react";
import { bridgeApi } from "../../api";
import type { McpElicitationRequest, McpServerStatus, McpTaskRecord } from "../../types";

function mcpStatusBadge(status: McpServerStatus["status"]): string {
  if (status === "live") return "badge badge-live";
  if (status === "disabled") return "badge badge-neutral";
  return "badge badge-unavailable";
}

export const McpHubTab: React.FC = () => {
  const [servers, setServers] = useState<McpServerStatus[]>([]);
  const [tasks, setTasks] = useState<McpTaskRecord[]>([]);
  const [elicitations, setElicitations] = useState<McpElicitationRequest[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Add server form state
  const [serverId, setServerId] = useState("");
  const [name, setName] = useState("");
  const [transport, setTransport] = useState<"stdio" | "http">("stdio");
  const [command, setCommand] = useState("python3");
  const [argsText, setArgsText] = useState("");
  const [url, setUrl] = useState("");
  const [bearerToken, setBearerToken] = useState("");
  const [defaultMode, setDefaultMode] = useState<"read_only" | "approval_gated">("approval_gated");

  // Pending elicitation form answers keyed by elicitation_id -> field -> value
  const [formValues, setFormValues] = useState<Record<string, Record<string, unknown>>>({});
  const [urlConsent, setUrlConsent] = useState<Record<string, boolean>>({});

  const refreshAll = useCallback(async () => {
    try {
      const [srvRes, taskRes, elicitRes] = await Promise.all([
        bridgeApi.mcpHubListServers(),
        bridgeApi.mcpHubListTasks(),
        bridgeApi.mcpHubListElicitations()
      ]);
      setServers(srvRes.servers ?? []);
      setTasks(taskRes.tasks ?? []);
      setElicitations(elicitRes.elicitations ?? []);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleSaveServer = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErrorMsg(null);
    setNotice(null);
    try {
      const cleanId = serverId.trim().toLowerCase();
      const parsedArgs = argsText
        .split(/\s+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const payload: Record<string, unknown> = {
        server_id: cleanId,
        name: name.trim() || cleanId,
        transport,
        enabled: true,
        default_mode: defaultMode
      };
      if (transport === "stdio") {
        payload.command = command.trim();
        payload.args = parsedArgs;
      } else {
        payload.url = url.trim();
      }
      await bridgeApi.mcpHubUpsertServer(payload);
      if (transport === "http" && bearerToken.trim()) {
        await bridgeApi.setApiKey(`mcp_token_${cleanId}`, bearerToken.trim());
        setBearerToken("");
      }
      setServerId("");
      setName("");
      setArgsText("");
      setUrl("");
      setNotice(`Saved MCP server '${cleanId}'.`);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshServer = async (sid: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await bridgeApi.mcpHubRefreshServer(sid);
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteServer = async (sid: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await bridgeApi.mcpHubDeleteServer(sid);
      await bridgeApi.clearApiKey(`mcp_token_${sid}`).catch(() => {});
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleToolPolicy = async (
    sid: string,
    toolName: string,
    enabled: boolean,
    mode: "read_only" | "approval_gated"
  ) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await bridgeApi.mcpHubSetToolPolicy({ serverId: sid, toolName, enabled, mode });
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRespondElicitation = async (
    req: McpElicitationRequest,
    action: "accept" | "decline" | "cancel"
  ) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await bridgeApi.mcpHubRespondElicitation({
        elicitationId: req.elicitation_id,
        action,
        content: req.mode === "form" && action === "accept" ? (formValues[req.elicitation_id] ?? {}) : null,
        urlConsentGranted: req.mode === "url" && action === "accept" ? Boolean(urlConsent[req.elicitation_id]) : false
      });
      await refreshAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const pendingElicitations = elicitations.filter((item) => item.status === "pending");

  return (
    <div className="card" data-testid="settings-section-mcp-hub">
      <div className="card-header">
        <h3>
          <Server size={14} aria-hidden="true" /> External MCP Client Hub (2026-07-28)
        </h3>
        <button type="button" className="btn btn-sm" onClick={() => void refreshAll()} disabled={busy}>
          <RefreshCw size={12} aria-hidden="true" /> Refresh
        </button>
      </div>
      <p className="muted-note">
        Policy-governed stdio &amp; Streamable HTTP MCP servers. Write or destructive tools ALWAYS route
        through controlled human approvals; external payloads are tagged <code>untrusted_data</code>.
      </p>

      {errorMsg ? <div className="error-banner">{errorMsg}</div> : null}
      {notice ? <div className="muted-note">{notice}</div> : null}

      <form className="mcp-add-form" onSubmit={handleSaveServer}>
        <div className="form-grid-two">
          <div className="field-row">
            <label htmlFor="mcp-server-id">Server ID</label>
            <input
              id="mcp-server-id"
              value={serverId}
              onChange={(e) => setServerId(e.target.value)}
              placeholder="e.g. filesystem"
              required
            />
          </div>
          <div className="field-row">
            <label htmlFor="mcp-server-name">Display Name</label>
            <input
              id="mcp-server-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Local Notes MCP"
            />
          </div>
          <div className="field-row">
            <label htmlFor="mcp-transport">Transport</label>
            <select
              id="mcp-transport"
              value={transport}
              onChange={(e) => setTransport(e.target.value === "http" ? "http" : "stdio")}
            >
              <option value="stdio">stdio (Subprocess)</option>
              <option value="http">Streamable HTTP</option>
            </select>
          </div>
          <div className="field-row">
            <label htmlFor="mcp-default-mode">Default Tool Mode</label>
            <select
              id="mcp-default-mode"
              value={defaultMode}
              onChange={(e) =>
                setDefaultMode(e.target.value === "read_only" ? "read_only" : "approval_gated")
              }
            >
              <option value="approval_gated">Approval-Gated (Recommended)</option>
              <option value="read_only">Read-Only Direct</option>
            </select>
          </div>
        </div>

        {transport === "stdio" ? (
          <div className="form-grid-two">
            <div className="field-row">
              <label htmlFor="mcp-command">Executable (No shells)</label>
              <input
                id="mcp-command"
                value={command}
                onChange={(e) => setCommand(e.target.value)}
                placeholder="python3 or npx"
                required
              />
            </div>
            <div className="field-row">
              <label htmlFor="mcp-args">Args (space-separated)</label>
              <input
                id="mcp-args"
                value={argsText}
                onChange={(e) => setArgsText(e.target.value)}
                placeholder="-m my_mcp_server"
              />
            </div>
          </div>
        ) : (
          <div className="form-grid-two">
            <div className="field-row">
              <label htmlFor="mcp-url">Streamable HTTP URL (HTTPS or Tailscale/Loopback HTTP)</label>
              <input
                id="mcp-url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://mcp.example.com/mcp"
                required
              />
            </div>
            <div className="field-row">
              <label htmlFor="mcp-token">Bearer Token (Stored in OS Keyring)</label>
              <input
                id="mcp-token"
                type="password"
                value={bearerToken}
                onChange={(e) => setBearerToken(e.target.value)}
                placeholder="Optional bearer secret"
                autoComplete="off"
              />
            </div>
          </div>
        )}

        <div className="btn-row">
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Save External MCP Server
          </button>
        </div>
      </form>

      {pendingElicitations.length > 0 ? (
        <div className="stack-list">
          <h4>Pending MCP Elicitations</h4>
          {pendingElicitations.map((req) => (
            <div key={req.elicitation_id} className="subcard" data-testid={`elicit-${req.elicitation_id}`}>
              <div className="chat-toolbar">
                <strong>
                  <ShieldAlert size={13} aria-hidden="true" /> {req.server_id} ({req.mode.toUpperCase()})
                </strong>
                <span className="badge badge-stale">INPUT REQUIRED</span>
              </div>
              <p>{req.message}</p>
              {req.mode === "url" ? (
                <div>
                  <p className="mono">{req.url}</p>
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={Boolean(urlConsent[req.elicitation_id])}
                      onChange={(e) =>
                        setUrlConsent((prev) => ({
                          ...prev,
                          [req.elicitation_id]: e.target.checked
                        }))
                      }
                    />
                    <span>I verified requesting server {req.server_id} and consent to approve this URL.</span>
                  </label>
                </div>
              ) : req.requested_schema?.properties ? (
                <div className="stack-list">
                  {Object.entries(req.requested_schema.properties).map(([field, spec]) => (
                    <div key={field} className="field-row">
                      <label htmlFor={`elicit-${req.elicitation_id}-${field}`}>
                        {spec.title ?? field}
                      </label>
                      <input
                        id={`elicit-${req.elicitation_id}-${field}`}
                        type={spec.type === "integer" || spec.type === "number" ? "number" : "text"}
                        value={String(formValues[req.elicitation_id]?.[field] ?? spec.default ?? "")}
                        onChange={(e) => {
                          const raw = e.target.value;
                          const val =
                            spec.type === "integer"
                              ? Number.parseInt(raw || "0", 10)
                              : spec.type === "number"
                                ? Number.parseFloat(raw || "0")
                                : raw;
                          setFormValues((prev) => ({
                            ...prev,
                            [req.elicitation_id]: {
                              ...(prev[req.elicitation_id] ?? {}),
                              [field]: val
                            }
                          }));
                        }}
                      />
                    </div>
                  ))}
                </div>
              ) : null}
              <div className="btn-row">
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={
                    busy || (req.mode === "url" && !urlConsent[req.elicitation_id])
                  }
                  onClick={() => void handleRespondElicitation(req, "accept")}
                >
                  Accept
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => void handleRespondElicitation(req, "decline")}
                >
                  Decline
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={busy}
                  onClick={() => void handleRespondElicitation(req, "cancel")}
                >
                  Cancel
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      <div className="stack-list">
        <h4>Configured Servers ({servers.length})</h4>
        {servers.length === 0 ? (
          <p className="muted-note">No external MCP servers configured yet.</p>
        ) : (
          servers.map((srv) => (
            <div key={srv.server_id} className="subcard" data-testid={`mcp-server-${srv.server_id}`}>
              <div className="chat-toolbar">
                <span>
                  <strong>{srv.name}</strong> (<code>{srv.server_id}</code> · {srv.transport})
                </span>
                <span className="btn-row">
                  <span className={mcpStatusBadge(srv.status)}>{srv.status.toUpperCase()}</span>
                  {srv.token_configured ? <span className="badge badge-live">Keyring Token</span> : null}
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() =>
                      void bridgeApi
                        .mcpHubUpsertServer({ server_id: srv.server_id, enabled: !srv.enabled })
                        .then(refreshAll)
                    }
                    data-testid={`toggle-server-${srv.server_id}`}
                  >
                    {srv.enabled ? "Disable" : "Enable"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy || !srv.enabled}
                    onClick={() => void handleRefreshServer(srv.server_id)}
                  >
                    Connect / Discover
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={busy}
                    onClick={() => void handleDeleteServer(srv.server_id)}
                    aria-label={`Remove ${srv.server_id}`}
                  >
                    <Trash2 size={12} aria-hidden="true" /> Remove
                  </button>
                </span>
              </div>
              {srv.last_error ? <div className="error-banner">{srv.last_error}</div> : null}
              {srv.tools.length > 0 ? (
                <div className="stack-list">
                  {srv.tools.map((tool) => (
                    <div key={tool.name} className="chat-toolbar">
                      <span>
                        <code>{tool.name}</code>{" "}
                        <span className="muted-note">{tool.description}</span>
                      </span>
                      <span className="btn-row">
                        <label className="checkbox-row">
                          <input
                            type="checkbox"
                            checked={tool.enabled}
                            onChange={(e) =>
                              void handleToolPolicy(
                                srv.server_id,
                                tool.name,
                                e.target.checked,
                                tool.effective_mode
                              )
                            }
                          />
                          <span>Enabled</span>
                        </label>
                        <select
                          aria-label={`Mode for ${tool.name}`}
                          value={tool.effective_mode}
                          onChange={(e) =>
                            void handleToolPolicy(
                              srv.server_id,
                              tool.name,
                              tool.enabled,
                              e.target.value === "read_only" ? "read_only" : "approval_gated"
                            )
                          }
                        >
                          <option value="approval_gated">Approval-Gated</option>
                          <option value="read_only">Read-Only</option>
                        </select>
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ))
        )}
      </div>

      {tasks.length > 0 ? (
        <div className="stack-list">
          <h4>Recent MCP Async Tasks ({tasks.length})</h4>
          {tasks.slice(0, 6).map((task) => (
            <div key={task.task_id} className="chat-toolbar">
              <span>
                <code>{task.server_id}.{task.tool_name}</code> · <span>{task.status}</span>{" "}
                {task.status_message ? <span className="muted-note">— {task.status_message}</span> : null}
              </span>
              <span className="btn-row">
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void bridgeApi.mcpHubGetTask(task.server_id, task.task_id).then(refreshAll)}
                >
                  Poll
                </button>
                {task.status === "working" || task.status === "input_required" ? (
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => void bridgeApi.mcpHubCancelTask(task.server_id, task.task_id).then(refreshAll)}
                  >
                    Cancel
                  </button>
                ) : null}
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
};
