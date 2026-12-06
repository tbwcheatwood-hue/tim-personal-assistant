import React, { useEffect, useRef } from "react";
import { bridgeApi } from "./api";
import { ApprovalQueue } from "./components/ApprovalQueue";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { CommandPalette } from "./components/CommandPalette";
import { InspectorPane } from "./components/InspectorPane";
import { NavRail } from "./components/NavRail";
import { ObservabilityView } from "./components/ObservabilityView";
import { ResizeHandle } from "./components/ResizeHandle";
import { SettingsView } from "./components/SettingsView";
import { TelemetryHeader } from "./components/TelemetryHeader";
import { TitleBar } from "./components/TitleBar";
import { approvalStore } from "./stores/approvalStore";
import { chatStore } from "./stores/chatStore";
import { kayockVoiceStore } from "./stores/kayockVoiceStore";
import {
  layoutStore,
  MAX_INSPECTOR_WIDTH,
  MAX_RAIL_WIDTH,
  MIN_INSPECTOR_WIDTH,
  MIN_RAIL_WIDTH,
  useLayoutSelector
} from "./stores/layoutStore";
import { settingsStore, useSettingsSelector } from "./stores/settingsStore";
import { telemetryStore, useTelemetrySelector } from "./stores/telemetryStore";

const ErrorBannerSlot: React.FC = React.memo(() => {
  const errorBanner = useTelemetrySelector((s) => s.errorBanner);
  if (!errorBanner) return null;
  return (
    <div className="error-banner" role="alert" data-testid="global-error-banner">
      {errorBanner}
    </div>
  );
});

ErrorBannerSlot.displayName = "ErrorBannerSlot";

const SettingsContainer: React.FC = React.memo(() => {
  const settingsData = useSettingsSelector((s) => s.settingsData);
  const geminiKeyStatus = useSettingsSelector((s) => s.geminiKeyStatus);
  const temuKeyStatus = useSettingsSelector((s) => s.temuKeyStatus);
  const allowlist = useSettingsSelector((s) => s.allowlist);
  const voiceDevices = useSettingsSelector((s) => s.voiceDevices);
  const shortcutStatus = useSettingsSelector((s) => s.shortcutStatus);
  const safety = useTelemetrySelector((s) => s.safety);

  return (
    <SettingsView
      settingsData={settingsData}
      safety={safety}
      geminiKeyStatus={geminiKeyStatus}
      temuKeyStatus={temuKeyStatus}
      allowlist={allowlist}
      voiceDevices={voiceDevices}
      shortcutStatus={shortcutStatus}
      onSaveSettings={(patch) => settingsStore.saveSettings(patch)}
      onSaveApiKey={(name, value) => settingsStore.saveApiKey(name, value)}
      onClearApiKey={(name) => settingsStore.clearApiKey(name)}
      onTestGeminiKey={(transientKey) => bridgeApi.testGeminiConnection(transientKey)}
      onSaveAllowlist={(payload) => settingsStore.saveAllowlist(payload)}
      onRefreshVoiceDevices={() => settingsStore.refreshVoiceDevices()}
      onToggleSafety={(patch) => telemetryStore.updateSafetyPatch(patch)}
      onCheckShortcut={() => settingsStore.checkShortcutStatus()}
      onCreateShortcut={(includeDesktop, overwrite) =>
        bridgeApi.createDesktopShortcut({ includeDesktop, overwrite })
      }
      onSetLaunchOnStartup={async (enabled) => {
        await bridgeApi.setLaunchOnStartup(enabled);
      }}
    />
  );
});

SettingsContainer.displayName = "SettingsContainer";

export const App: React.FC = () => {
  const activeTab = useLayoutSelector((s) => s.activeTab);
  const customTitlebar = useLayoutSelector((s) => s.customTitlebar);
  const inspectorCollapsed = useLayoutSelector((s) => s.inspectorCollapsed);
  const railWidth = useLayoutSelector((s) => s.railWidth);
  const inspectorWidth = useLayoutSelector((s) => s.inspectorWidth);

  const shellRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = shellRef.current;
    if (!el) return;
    el.style.setProperty("--rail-width", `${railWidth}px`);
    el.style.setProperty("--inspector-width", `${inspectorWidth}px`);
  }, [railWidth, inspectorWidth]);

  useEffect(() => {
    layoutStore.syncWindowChrome();
    void telemetryStore.refreshStatus();
    void chatStore.refreshModels();
    void approvalStore.refreshQueue();
    void chatStore.refreshVoice();
    void settingsStore.refreshSettings();
    void kayockVoiceStore.refreshStatus();
    return telemetryStore.startPolling(5000);
  }, []);

  useEffect(() => {
    let disposed = false;
    let unlistenChat: (() => void) | undefined;
    let unlistenLife: (() => void) | undefined;

    void bridgeApi
      .onChatEvent((ev) => {
        chatStore.handleChatEvent(ev);
      })
      .then((fn) => {
        if (disposed) fn();
        else unlistenChat = fn;
      });

    void bridgeApi
      .onLifecycleEvent((ev) => {
        const prevState = telemetryStore.getSnapshot().lifecycle.state;
        telemetryStore.setLifecycle(ev);
        if (ev.state === "connected" && prevState !== "connected") {
          void telemetryStore.refreshStatus();
          void chatStore.refreshModels();
          void approvalStore.refreshQueue();
        }
      })
      .then((fn) => {
        if (disposed) fn();
        else unlistenLife = fn;
      });

    return () => {
      disposed = true;
      unlistenChat?.();
      unlistenLife?.();
    };
  }, []);

  useEffect(() => {
    const onGlobalKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === "Escape" &&
        !layoutStore.getSnapshot().commandPaletteOpen &&
        chatStore.getSnapshot().streaming
      ) {
        e.preventDefault();
        void chatStore.stopStreaming();
        return;
      }
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "k") {
        e.preventDefault();
        layoutStore.toggleCommandPalette();
        return;
      }
      if (mod && !e.shiftKey && e.key === "b") {
        e.preventDefault();
        layoutStore.toggleInspector();
        return;
      }
      if (mod && !e.shiftKey && e.key === "1") {
        e.preventDefault();
        layoutStore.setActiveTab("chat");
      } else if (mod && !e.shiftKey && e.key === "2") {
        e.preventDefault();
        layoutStore.setActiveTab("approvals");
        void approvalStore.refreshQueue();
      } else if (mod && !e.shiftKey && e.key === "3") {
        e.preventDefault();
        layoutStore.setActiveTab("observability");
        void telemetryStore.refreshStatus();
      } else if (mod && !e.shiftKey && e.key === "4") {
        e.preventDefault();
        layoutStore.setActiveTab("settings");
        void settingsStore.refreshSettings();
      }
    };
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, []);

  return (
    <div className="app-shell" data-testid="app-shell">
      {customTitlebar ? <TitleBar /> : null}
      <TelemetryHeader />

      <div
        ref={shellRef}
        className={`workspace-shell ${inspectorCollapsed ? "inspector-collapsed" : ""}`}
        data-testid="workspace-shell"
      >
        <NavRail />

        <ResizeHandle
          target="rail"
          containerRef={shellRef}
          currentWidth={railWidth}
          min={MIN_RAIL_WIDTH}
          max={MAX_RAIL_WIDTH}
          onCommit={(w) => layoutStore.setRailWidth(w)}
        />

        <main className="main-pane">
          <ErrorBannerSlot />
          {activeTab === "chat" ? <ChatWorkspace /> : null}
          {activeTab === "approvals" ? <ApprovalQueue /> : null}
          {activeTab === "observability" ? <ObservabilityView /> : null}
          {activeTab === "settings" ? <SettingsContainer /> : null}
        </main>

        {!inspectorCollapsed ? (
          <>
            <ResizeHandle
              target="inspector"
              containerRef={shellRef}
              currentWidth={inspectorWidth}
              min={MIN_INSPECTOR_WIDTH}
              max={MAX_INSPECTOR_WIDTH}
              onCommit={(w) => layoutStore.setInspectorWidth(w)}
            />
            <InspectorPane />
          </>
        ) : null}
      </div>

      <CommandPalette />
    </div>
  );
};
