import React, { useState } from "react";
import type {
  GeminiTestResult,
  ProviderId,
  RoutingMode,
  SecretStatus,
  UserSettings
} from "../../types";
import type { SettingsDraftProps } from "./types";

const GEMINI_MODEL_OPTIONS = [
  "gemini-4-hydrogen",
  "gemini-4-neon",
  "gemini-4-argon",
  "gemini-4-carbon",
  "gemini-3.5-flash-lite"
];

interface ApiSettingsTabProps extends SettingsDraftProps {
  geminiKeyStatus: SecretStatus | null;
  temuKeyStatus: SecretStatus | null;
  onSaveApiKey: (name: "gemini_api_key" | "temu_borg_api_key", value: string) => Promise<void>;
  onClearApiKey: (name: "gemini_api_key" | "temu_borg_api_key") => Promise<void>;
  onTestGeminiKey: (transientKey?: string) => Promise<GeminiTestResult>;
}

export const ApiSettingsTab: React.FC<ApiSettingsTabProps> = ({
  current,
  setDraft,
  busy,
  runAction,
  onSaveSettings,
  geminiKeyStatus,
  temuKeyStatus,
  onSaveApiKey,
  onClearApiKey,
  onTestGeminiKey
}) => {
  const [geminiInput, setGeminiInput] = useState("");
  const [showGeminiKey, setShowGeminiKey] = useState(false);
  const [geminiTestResult, setGeminiTestResult] = useState<GeminiTestResult | null>(null);
  const [temuInput, setTemuInput] = useState("");
  const [showTemuKey, setShowTemuKey] = useState(false);

  return (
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
          <label className="settings-field">
            <span>Smart Model Routing Mode</span>
            <select
              className="select-input"
              value={current.routing_mode ?? "manual"}
              onChange={(e) =>
                setDraft({ ...current, routing_mode: e.target.value as RoutingMode })
              }
              data-testid="setting-routing-mode"
            >
              <option value="manual">Manual (Use Selected Provider)</option>
              <option value="auto_smart">
                Auto-Smart (Short/Vault -&gt; Local, Multimodal -&gt; Gemini)
              </option>
              <option value="local_only_strict">
                Local-Only Strict (Never Call Cloud Gemini)
              </option>
            </select>
          </label>
          <label className="settings-field">
            <span>Fallback Chain (Comma-separated)</span>
            <input
              type="text"
              className="text-input"
              value={(current.routing_fallback_chain ?? ["temu-borg", "lm-studio", "gemini"]).join(", ")}
              onChange={(e) => {
                const list = e.target.value
                  .split(",")
                  .map((s) => s.trim())
                  .filter(
                    (s): s is ProviderId =>
                      s === "temu-borg" || s === "lm-studio" || s === "gemini"
                  );
                setDraft({
                  ...current,
                  routing_fallback_chain: list.length ? list : ["temu-borg", "lm-studio", "gemini"]
                });
              }}
              data-testid="setting-fallback-chain"
            />
          </label>
          <label className="settings-field">
            <span>Gemini Input Cost ($ / 1M tokens)</span>
            <input
              type="number"
              min={0}
              max={500}
              step={0.01}
              className="text-input"
              value={current.gemini_input_cost_per_1m ?? 0.35}
              onChange={(e) =>
                setDraft({
                  ...current,
                  gemini_input_cost_per_1m: Number(e.target.value) || 0
                })
              }
              data-testid="setting-gemini-in-cost"
            />
          </label>
          <label className="settings-field">
            <span>Gemini Output Cost ($ / 1M tokens)</span>
            <input
              type="number"
              min={0}
              max={500}
              step={0.01}
              className="text-input"
              value={current.gemini_output_cost_per_1m ?? 1.05}
              onChange={(e) =>
                setDraft({
                  ...current,
                  gemini_output_cost_per_1m: Number(e.target.value) || 0
                })
              }
              data-testid="setting-gemini-out-cost"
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
                    temu_borg_base_url: current.temu_borg_base_url,
                    routing_mode: current.routing_mode ?? "manual",
                    routing_fallback_chain: current.routing_fallback_chain ?? [
                      "temu-borg",
                      "lm-studio",
                      "gemini"
                    ],
                    gemini_input_cost_per_1m: current.gemini_input_cost_per_1m ?? 0.35,
                    gemini_output_cost_per_1m: current.gemini_output_cost_per_1m ?? 1.05
                  } as Partial<UserSettings>);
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
  );
};
