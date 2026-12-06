import React, { useState } from "react";
import { Check, Copy, Wrench } from "lucide-react";
import { inferToolAdapter, inferToolIndicator } from "../stores/chatStore";
import type { ChatToolTrace } from "../types";

function indicatorBadgeClass(indicator: "live" | "stale" | "simulated" | "unavailable"): string {
  if (indicator === "live") return "badge badge-live";
  if (indicator === "stale") return "badge badge-stale";
  if (indicator === "simulated") return "badge badge-simulated";
  return "badge badge-unavailable";
}

export const ToolCallCard: React.FC<{ tool: ChatToolTrace }> = React.memo(({ tool }) => {
  const [copied, setCopied] = useState(false);

  const adapter = tool.adapter ?? inferToolAdapter(tool.name);
  const indicator = tool.result
    ? (tool.status_indicator ?? inferToolIndicator(tool.result))
    : null;

  const outputPayload = JSON.stringify(tool.result ?? {}, null, 2);

  const handleCopyOutput = () => {
    void navigator.clipboard?.writeText?.(outputPayload);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1400);
  };

  return (
    <details className="tool-card" data-testid={`tool-card-${tool.call_id}`}>
      <summary>
        <span className="tool-card-left">
          <Wrench size={12} aria-hidden="true" />
          <code>{tool.name}</code>
          <span className="badge badge-neutral">{adapter}</span>
          {tool.untrusted_data ? <span className="badge badge-stale">untrusted_data</span> : null}
        </span>

        <span className="tool-card-right">
          {typeof tool.latency_ms === "number" ? (
            <span className="muted-note mono">{tool.latency_ms} ms</span>
          ) : null}
          {indicator ? (
            <span className={indicatorBadgeClass(indicator)}>{indicator.toUpperCase()}</span>
          ) : (
            <span className="badge badge-stale">RUNNING</span>
          )}
        </span>
      </summary>

      <div className="tool-card-body">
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
