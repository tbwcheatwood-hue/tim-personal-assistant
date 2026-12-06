import React from "react";
import {
  Activity,
  BookOpen,
  Calendar,
  Command,
  Database,
  MessageSquare,
  PanelRightClose,
  PanelRightOpen,
  RotateCcw,
  Server,
  Settings,
  ShieldCheck
} from "lucide-react";
import { approvalStore } from "../stores/approvalStore";
import { layoutStore, useLayoutSelector } from "../stores/layoutStore";
import { settingsStore } from "../stores/settingsStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";

export const NavRail: React.FC = React.memo(() => {
  const activeTab = useLayoutSelector((s) => s.activeTab);
  const inspectorCollapsed = useLayoutSelector((s) => s.inspectorCollapsed);
  const pendingTotal = useTelemetrySelector((s) => s.pendingTotal);

  return (
    <nav className="nav-rail" aria-label="Main navigation" data-testid="nav-rail">
      <div className="nav-group">
        <div className="nav-section-label">Workspace</div>
        <button
          type="button"
          className={`nav-btn ${activeTab === "chat" ? "active" : ""}`}
          onClick={() => layoutStore.setActiveTab("chat")}
          data-testid="nav-chat"
        >
          <span className="nav-btn-label">
            <MessageSquare size={15} aria-hidden="true" />
            <span>Assistant Chat</span>
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "calendar" ? "active" : ""}`}
          onClick={() => layoutStore.setActiveTab("calendar")}
          data-testid="nav-calendar"
        >
          <span className="nav-btn-label">
            <Calendar size={15} aria-hidden="true" />
            <span>Calendar &amp; Tasks</span>
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "homelab" ? "active" : ""}`}
          onClick={() => layoutStore.setActiveTab("homelab")}
          data-testid="nav-homelab"
        >
          <span className="nav-btn-label">
            <Server size={15} aria-hidden="true" />
            <span>Homelab</span>
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "memory" ? "active" : ""}`}
          onClick={() => layoutStore.setActiveTab("memory")}
          data-testid="nav-memory"
        >
          <span className="nav-btn-label">
            <Database size={15} aria-hidden="true" />
            <span>Memory</span>
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "vault" ? "active" : ""}`}
          onClick={() => layoutStore.setActiveTab("vault")}
          data-testid="nav-vault"
        >
          <span className="nav-btn-label">
            <BookOpen size={15} aria-hidden="true" />
            <span>Knowledge Vault</span>
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "approvals" ? "active" : ""}`}
          onClick={() => {
            layoutStore.setActiveTab("approvals");
            void approvalStore.refreshQueue();
          }}
        >
          <span className="nav-btn-label">
            <ShieldCheck size={15} aria-hidden="true" />
            <span>Approvals</span>
          </span>
          <span
            className={`badge ${pendingTotal > 0 ? "badge-stale" : "badge-neutral"}`}
            data-testid="pending-badge"
          >
            {pendingTotal}
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "observability" ? "active" : ""}`}
          onClick={() => {
            layoutStore.setActiveTab("observability");
            void telemetryStore.refreshStatus();
          }}
        >
          <span className="nav-btn-label">
            <Activity size={15} aria-hidden="true" />
            <span>Observability</span>
          </span>
        </button>

        <button
          type="button"
          className={`nav-btn ${activeTab === "settings" ? "active" : ""}`}
          onClick={() => {
            layoutStore.setActiveTab("settings");
            void settingsStore.refreshSettings();
            void settingsStore.refreshHotkeyStatus();
          }}
        >
          <span className="nav-btn-label">
            <Settings size={15} aria-hidden="true" />
            <span>Settings</span>
          </span>
        </button>
      </div>

      <div className="nav-footer">
        <button
          type="button"
          className="nav-btn"
          data-testid="open-command-palette-btn"
          onClick={() => layoutStore.setCommandPaletteOpen(true)}
        >
          <span className="nav-btn-label">
            <Command size={14} aria-hidden="true" />
            <span>Commands</span>
          </span>
          <span className="muted-note">Ctrl+K</span>
        </button>

        <button
          type="button"
          className="nav-btn"
          data-testid="toggle-inspector-btn"
          onClick={() => layoutStore.toggleInspector()}
        >
          <span className="nav-btn-label">
            {inspectorCollapsed ? (
              <PanelRightOpen size={14} aria-hidden="true" />
            ) : (
              <PanelRightClose size={14} aria-hidden="true" />
            )}
            <span>{inspectorCollapsed ? "Show Inspector" : "Hide Inspector"}</span>
          </span>
        </button>

        <button
          type="button"
          className="nav-btn"
          data-testid="reset-layout-btn"
          onClick={() => layoutStore.resetLayout()}
        >
          <span className="nav-btn-label">
            <RotateCcw size={14} aria-hidden="true" />
            <span>Reset Layout</span>
          </span>
        </button>
      </div>
    </nav>
  );
});

NavRail.displayName = "NavRail";
