import React, { useState } from "react";
import { Check, Copy, Wrench } from "lucide-react";
import { bridgeApi } from "../api";
import { inferToolAdapter, inferToolIndicator } from "../stores/chatStore";
import type { ChatToolTrace, McpTaskRecord } from "../types";

function indicatorBadgeClass(indicator: "live" | "stale" | "simulated" | "unavailable"): string {
  if (indicator === "live") return "badge badge-live";
  if (indicator === "stale") return "badge badge-stale";
  if (indicator === "simulated") return "badge badge-simulated";
  return "badge badge-unavailable";
}

function taskStatusBadgeClass(status: McpTaskRecord["status"]): string {
  if (status === "completed") return "badge badge-live";
  if (status === "working" || status === "input_required") return "badge badge-stale";
  if (status === "cancelled") return "badge badge-neutral";
  return "badge badge-unavailable";
}

export const ToolCallCard: React.FC<{ tool: ChatToolTrace }> = React.memo(({ tool }) => {
  const [copied, setCopied] = useState(false);
  const [liveTask, setLiveTask] = useState<McpTaskRecord | null>(tool.mcp_task ?? null);
  const [urlConsent, setUrlConsent] = useState(false);
  const [formValues, setFormValues] = useState<Record<string, unknown>>({});
  const [elicitNote, setElicitNote] = useState<string | null>(null);

  const adapter = tool.adapter ?? inferToolAdapter(tool.name);
  const indicator = tool.result
    ? (tool.status_indicator ?? inferToolIndicator(tool.result))
    : null;
  const activeTask = liveTask ?? tool.mcp_task ?? null;
  const elicitation = tool.mcp_elicitation ?? null;

  const outputPayload = JSON.stringify(tool.result ?? {}, null, 2);

  const handleCopyOutput = () => {
    void navigator.clipboard?.writeText?.(outputPayload);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1400);
  };

  const handlePollTask = async () => {
    if (!activeTask) return;
    try {
      const res = await bridgeApi.mcpHubGetTask(activeTask.server_id, activeTask.task_id);
      setLiveTask(res.task);
    } catch (err) {
      setElicitNote(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCancelTask = async () => {
    if (!activeTask) return;
    try {
      const res = await bridgeApi.mcpHubCancelTask(activeTask.server_id, activeTask.task_id);
      setLiveTask(res.task);
    } catch (err) {
      setElicitNote(err instanceof Error ? err.message : String(err));
    }
  };

  const handleElicitDecision = async (action: "accept" | "decline" | "cancel") => {
    if (!elicitation) return;
    try {
      const res = await bridgeApi.mcpHubRespondElicitation({
        elicitationId: elicitation.elicitation_id,
        action,
        content: elicitation.mode === "form" && action === "accept" ? formValues : null,
        urlConsentGranted: elicitation.mode === "url" && action === "accept" ? urlConsent : false
      });
      setElicitNote(`Elicitation ${res.elicitation.status}`);
    } catch (err) {
      setElicitNote(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <details className="tool-card" data-testid={`tool-card-${tool.call_id}`}>
      <summary>
        <span className="tool-card-left">
          <Wrench size={12} aria-hidden="true" />
          <code>{tool.name}</code>
          <span className="badge badge-neutral">{adapter}</span>
          {tool.mcp_server_id ? (
            <span className="badge badge-neutral">mcp:{tool.mcp_server_id}</span>
          ) : null}
          {tool.untrusted_data ? <span className="badge badge-stale">untrusted_data</span> : null}
        </span>

        <span className="tool-card-right">
          {typeof tool.latency_ms === "number" ? (
            <span className="muted-note mono">{tool.latency_ms} ms</span>
          ) : null}
          {activeTask ? (
            <span className={taskStatusBadgeClass(activeTask.status)}>
              TASK: {activeTask.status.toUpperCase()}
            </span>
          ) : indicator ? (
            <span className={indicatorBadgeClass(indicator)}>{indicator.toUpperCase()}</span>
          ) : (
            <span className="badge badge-stale">RUNNING</span>
          )}
        </span>
      </summary>

      <div className="tool-card-body">
        {activeTask ? (
          <div className="subcard" data-testid={`mcp-task-${activeTask.task_id}`}>
            <div className="chat-toolbar">
              <span>
                <strong>MCP Task</strong> <code>{activeTask.task_id}</code>
              </span>
              <span className="btn-row">
                <button type="button" className="btn btn-sm" onClick={() => void handlePollTask()}>
                  Poll Task
                </button>
                {activeTask.status === "working" || activeTask.status === "input_required" ? (
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => void handleCancelTask()}
                  >
                    Cancel Task
                  </button>
                ) : null}
              </span>
            </div>
            <progress
              className="progress-bar"
              value={activeTask.status === "completed" ? 100 : activeTask.status === "working" ? 55 : 25}
              max={100}
            />
            {activeTask.status_message ? (
              <p className="muted-note">{activeTask.status_message}</p>
            ) : null}
          </div>
        ) : null}

        {elicitation ? (
          <div className="subcard">
            <strong>
              Elicitation ({elicitation.server_id} · {elicitation.mode})
            </strong>
            <p>{elicitation.message}</p>
            {elicitation.mode === "url" && elicitation.url ? (
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={urlConsent}
                  onChange={(e) => setUrlConsent(e.target.checked)}
                />
                <span>Allow external URL: {elicitation.url}</span>
              </label>
            ) : elicitation.requested_schema?.properties ? (
              <div className="stack-list">
                {Object.entries(elicitation.requested_schema.properties)
                  .filter(
                    ([field]) =>
                      !/password|secret|token|api_?key|credential/i.test(field)
                  )
                  .map(([field, spec]) => (
                    <div key={field} className="field-row">
                      <label htmlFor={`card-elicit-${elicitation.elicitation_id}-${field}`}>
                        {spec.title ?? field}
                      </label>
                      <input
                        id={`card-elicit-${elicitation.elicitation_id}-${field}`}
                        type={spec.type === "integer" || spec.type === "number" ? "number" : "text"}
                        value={String(formValues[field] ?? spec.default ?? "")}
                        onChange={(e) =>
                          setFormValues((prev) => ({ ...prev, [field]: e.target.value }))
                        }
                      />
                    </div>
                  ))}
              </div>
            ) : null}
            <div className="btn-row">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={elicitation.mode === "url" && !urlConsent}
                onClick={() => void handleElicitDecision("accept")}
              >
                Accept
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleElicitDecision("decline")}
              >
                Decline
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleElicitDecision("cancel")}
              >
                Cancel
              </button>
            </div>
            {elicitNote ? <p className="muted-note">{elicitNote}</p> : null}
          </div>
        ) : null}

        <div>
          <span className="muted-note">Arguments</span>
          <pre className="code-block">{JSON.stringify(tool.arguments, null, 2)}</pre>
        </div>

        {tool.result ? (
          <div>
            <div className="chat-toolbar">
              <span className="muted-note">Result Payload</span>
              <button
                type="button"
                className="btn btn-sm"
                onClick={handleCopyOutput}
                aria-label={`Copy ${tool.name} output`}
              >
                {copied ? (
                  <Check size={12} aria-hidden="true" />
                ) : (
                  <Copy size={12} aria-hidden="true" />
                )}
                <span>{copied ? "Copied" : "Copy Output"}</span>
              </button>
            </div>
            <pre className="code-block">{outputPayload}</pre>
          </div>
        ) : null}
      </div>
    </details>
  );
});

ToolCallCard.displayName = "ToolCallCard";
