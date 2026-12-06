import React, { useEffect, useState } from "react";
import { layoutStore, useLayoutSelector } from "../stores/layoutStore";
import type { UserSettings } from "../types";
import { KayockVoiceMenu } from "./KayockVoiceMenu";
import { AdaptersTab } from "./settings/AdaptersTab";
import { ApiSettingsTab } from "./settings/ApiSettingsTab";
import { AppearanceTab } from "./settings/AppearanceTab";
import { McpHubTab } from "./settings/McpHubTab";
import { SecurityTab } from "./settings/SecurityTab";
import { SystemTab } from "./settings/SystemTab";
import type { SettingsViewProps } from "./settings/types";
import { VoiceTab } from "./settings/VoiceTab";

const SETTINGS_TABS = [
  ["api", "API & Models"],
  ["adapters", "Adapters & Homelab"],
  ["mcp-hub", "MCP Hub"],
  ["security", "Security & Approvals"],
  ["voice", "Voice & Audio"],
  ["kayock-voice", "Kayock Voice"],
  ["system", "Appearance & System"]
] as const;

export const SettingsView: React.FC<SettingsViewProps> = ({
  settingsData,
  safety,
  geminiKeyStatus,
  temuKeyStatus,
  allowlist,
  voiceDevices,
  shortcutStatus,
  hotkeyStatus,
  onSaveSettings,
  onSaveApiKey,
  onClearApiKey,
  onTestGeminiKey,
  onSaveAllowlist,
  onRefreshVoiceDevices,
  onToggleSafety,
  onCheckShortcut,
  onCreateShortcut,
  onSetLaunchOnStartup,
  onApplyGlobalHotkey,
  onSetMinimizeToTray,
  onRunAlertCheck
}) => {
  const section = useLayoutSelector((s) => s.settingsSection);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<UserSettings | null>(settingsData?.settings ?? null);

  useEffect(() => {
    if (settingsData?.settings) {
      setDraft(settingsData.settings);
    }
  }, [settingsData]);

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
          {SETTINGS_TABS.map(([id, label]) => (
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
        <ApiSettingsTab
          current={draft}
          setDraft={setDraft}
          busy={busy}
          runAction={runAction}
          onSaveSettings={onSaveSettings}
          geminiKeyStatus={geminiKeyStatus}
          temuKeyStatus={temuKeyStatus}
          onSaveApiKey={onSaveApiKey}
          onClearApiKey={onClearApiKey}
          onTestGeminiKey={onTestGeminiKey}
        />
      ) : null}

      {section === "adapters" ? (
        <AdaptersTab
          current={draft}
          setDraft={setDraft}
          busy={busy}
          runAction={runAction}
          onSaveSettings={onSaveSettings}
          availableAdapters={availableAdapters}
          allowlist={allowlist}
          onSaveAllowlist={onSaveAllowlist}
        />
      ) : null}

      {section === "mcp-hub" ? <McpHubTab /> : null}

      {section === "security" ? (
        <SecurityTab
          current={draft}
          setDraft={setDraft}
          busy={busy}
          runAction={runAction}
          onSaveSettings={onSaveSettings}
          safety={safety}
          onToggleSafety={onToggleSafety}
        />
      ) : null}

      {section === "voice" ? (
        <VoiceTab
          current={draft}
          setDraft={setDraft}
          busy={busy}
          runAction={runAction}
          onSaveSettings={onSaveSettings}
          voiceDevices={voiceDevices}
          onRefreshVoiceDevices={onRefreshVoiceDevices}
        />
      ) : null}

      {section === "kayock-voice" ? (
        <KayockVoiceMenu
          settings={draft}
          busy={busy}
          onSaveSettings={onSaveSettings}
          onRefreshDevices={onRefreshVoiceDevices}
        />
      ) : null}

      {section === "system" ? (
        <div className="card" data-testid="settings-section-system">
          <AppearanceTab />
          <hr className="settings-divider" />
          <SystemTab
            current={draft}
            setDraft={setDraft}
            busy={busy}
            runAction={runAction}
            onSaveSettings={onSaveSettings}
            shortcutStatus={shortcutStatus}
            hotkeyStatus={hotkeyStatus}
            onSetLaunchOnStartup={onSetLaunchOnStartup}
            onCheckShortcut={onCheckShortcut}
            onCreateShortcut={onCreateShortcut}
            onApplyGlobalHotkey={onApplyGlobalHotkey}
            onSetMinimizeToTray={onSetMinimizeToTray}
            onRunAlertCheck={onRunAlertCheck}
            onNotice={setNotice}
          />
        </div>
      ) : null}
    </section>
  );
};
