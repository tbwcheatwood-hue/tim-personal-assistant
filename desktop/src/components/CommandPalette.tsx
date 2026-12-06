import React, { useEffect, useMemo, useRef, useState } from "react";
import { Command } from "lucide-react";
import { bridgeApi } from "../api";
import { alertStore } from "../stores/alertStore";
import { approvalStore } from "../stores/approvalStore";
import { chatStore, useChatSelector } from "../stores/chatStore";
import { layoutStore, useLayoutSelector } from "../stores/layoutStore";
import { settingsStore } from "../stores/settingsStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import { threadStore } from "../stores/threadStore";

interface PaletteItem {
  id: string;
  label: string;
  category: string;
  keywords: string;
  run: () => void;
}

function fuzzyScore(query: string, target: string): number {
  const q = query.trim().toLowerCase();
  if (!q) return 1;
  const t = target.toLowerCase();
  if (t.includes(q)) return 100 - t.indexOf(q);
  let qi = 0;
  let score = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti++) {
    if (t[ti] === q[qi]) {
      score += 2;
      qi += 1;
    }
  }
  return qi === q.length ? score : -1;
}

export const CommandPalette: React.FC = React.memo(() => {
  const open = useLayoutSelector((s) => s.commandPaletteOpen);
  const models = useChatSelector((s) => s.models);
  const pendingTotal = useTelemetrySelector((s) => s.pendingTotal);
  const readOnlyMode = useTelemetrySelector((s) => s.safety.read_only_mode);

  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setSelectedIndex(0);
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const base: PaletteItem[] = [
      {
        id: "view-chat",
        label: "Switch View: Assistant Chat",
        category: "Navigation",
        keywords: "chat assistant messages",
        run: () => layoutStore.setActiveTab("chat")
      },
      {
        id: "view-calendar",
        label: "Switch View: Calendar & Tasks",
        category: "Navigation",
        keywords: "calendar tasks agenda schedule briefing",
        run: () => layoutStore.setActiveTab("calendar")
      },
      {
        id: "view-homelab",
        label: "Switch View: Homelab & Nodes",
        category: "Navigation",
        keywords: "homelab nodes gpu cpu vram temu borg services",
        run: () => layoutStore.setActiveTab("homelab")
      },
      {
        id: "view-memory",
        label: "Switch View: Shared Memory",
        category: "Navigation",
        keywords: "memory facts namespaces database",
        run: () => layoutStore.setActiveTab("memory")
      },
      {
        id: "view-vault",
        label: "Switch View: Local Knowledge Vault",
        category: "Navigation",
        keywords: "vault rag search documents folders embeddings fts5",
        run: () => layoutStore.setActiveTab("vault")
      },
      {
        id: "capture-screen-region",
        label: "Capture: Snap Screen Region to Chat",
        category: "Capture",
        keywords: "screenshot capture region snap screen image",
        run: () => {
          layoutStore.setActiveTab("chat");
          void chatStore.captureScreenRegion();
        }
      },
      {
        id: "capture-clipboard",
        label: "Capture: Attach Clipboard Context",
        category: "Capture",
        keywords: "clipboard paste image text context",
        run: () => {
          layoutStore.setActiveTab("chat");
          void chatStore.captureClipboardContext();
        }
      },
      {
        id: "new-chat-thread",
        label: "Chat: New Persistent Thread",
        category: "Chat",
        keywords: "new chat thread session",
        run: () => {
          layoutStore.setActiveTab("chat");
          void threadStore.createNewThread();
        }
      },
      {
        id: "toggle-threads-sidebar",
        label: "Chat: Toggle Threads Sidebar",
        category: "Layout",
        keywords: "threads sidebar history search",
        run: () => {
          layoutStore.setActiveTab("chat");
          layoutStore.toggleThreadsSidebar();
        }
      },
      {
        id: "generate-daily-briefing",
        label: "Briefing: Generate Daily Briefing",
        category: "Briefing",
        keywords: "daily briefing summary calendar homelab voice",
        run: () => {
          layoutStore.setActiveTab("calendar");
          void alertStore.refreshBriefing();
        }
      },
      {
        id: "toggle-quick-summon",
        label: "Window: Toggle Quick-Summon Bar",
        category: "Window",
        keywords: "quick summon bar popup hotkey",
        run: () => void bridgeApi.toggleQuickSummon?.()
      },
      {
        id: "view-approvals",
        label: `Jump to Pending Approvals (${pendingTotal})`,
        category: "Navigation",
        keywords: "approvals queue review memory action",
        run: () => {
          layoutStore.setActiveTab("approvals");
          void approvalStore.refreshQueue();
        }
      },
      {
        id: "view-observability",
        label: "Switch View: Observability & Telemetry",
        category: "Navigation",
        keywords: "observability telemetry temu borg adapters audit",
        run: () => {
          layoutStore.setActiveTab("observability");
          void telemetryStore.refreshStatus();
        }
      },
      {
        id: "view-settings",
        label: "Switch View: Settings",
        category: "Navigation",
        keywords: "settings keys api theme scale",
        run: () => {
          layoutStore.setActiveTab("settings");
          void settingsStore.refreshSettings();
        }
      },
      {
        id: "toggle-readonly",
        label: `Toggle Read-Only Mode (Currently ${readOnlyMode ? "ON" : "OFF"})`,
        category: "Safety",
        keywords: "read only mode safety gate",
        run: () => void telemetryStore.toggleReadOnly()
      },
      {
        id: "voice-mic",
        label: "Voice Capture: Start / Stop Microphone",
        category: "Voice",
        keywords: "voice stt mic record",
        run: () => {
          layoutStore.setActiveTab("chat");
          void chatStore.toggleMic(false);
        }
      },
      {
        id: "voice-stop",
        label: "Voice: Stop Audio Playback",
        category: "Voice",
        keywords: "tts stop audio mute",
        run: () => void chatStore.stopPlayback()
      },
      {
        id: "chat-hard-stop",
        label: "Chat: Hard Stop Active Stream",
        category: "Chat",
        keywords: "stop abort cancel kill chat stream",
        run: () => void chatStore.stopStreaming()
      },
      {
        id: "open-kayock-voice",
        label: "Open Kayock Voice Options",
        category: "Voice",
        keywords: "kayock voice options piper rvc kokoro speed volume",
        run: () => layoutStore.openKayockVoiceOptions()
      },
      {
        id: "toggle-inspector",
        label: "Workspace: Toggle Right Inspector",
        category: "Layout",
        keywords: "inspector pane panel toggle",
        run: () => layoutStore.toggleInspector()
      },
      {
        id: "reset-layout",
        label: "Workspace: Reset Layout",
        category: "Layout",
        keywords: "reset layout pane width default",
        run: () => layoutStore.resetLayout()
      },
      {
        id: "theme-lavender",
        label: "Theme: Lavender-Olive & Copper",
        category: "Theme",
        keywords: "theme lavender olive copper default",
        run: () => layoutStore.setTheme("lavender-olive-copper")
      },
      {
        id: "theme-copper-slate",
        label: "Theme: Copper-Slate",
        category: "Theme",
        keywords: "theme copper slate",
        run: () => layoutStore.setTheme("copper-slate")
      },
      {
        id: "theme-mono",
        label: "Theme: High-Contrast Mono",
        category: "Theme",
        keywords: "theme high contrast mono black white",
        run: () => layoutStore.setTheme("high-contrast-mono")
      }
    ];

    const geminiModels = (models?.gemini.models ?? []).map((m) => ({
      id: `model-gemini-${m.id}`,
      label: `Switch Model: Gemini / ${m.id}`,
      category: "Models",
      keywords: `gemini model switch ${m.id}`,
      run: () => {
        chatStore.selectModel("gemini", m.id);
        layoutStore.setActiveTab("chat");
      }
    }));

    const localModels = (models?.lm_studio.loaded_models ?? []).map((m) => ({
      id: `model-lm-${m.id}`,
      label: `Switch Model: LM Studio / ${m.id}`,
      category: "Models",
      keywords: `lm studio local model switch ${m.id}`,
      run: () => {
        chatStore.selectModel("lm-studio", m.id);
        layoutStore.setActiveTab("chat");
      }
    }));

    const temuModels = [
      ...(models?.temu_borg?.loaded_models ?? []),
      ...(models?.temu_borg?.available_models ?? [])
    ].map((m) => ({
      id: `model-temu-${m.id}`,
      label: `Switch Model: Temu Borg / ${m.id}`,
      category: "Models",
      keywords: `temu borg swarm model switch ${m.id}`,
      run: () => {
        chatStore.selectModel("temu-borg", m.id);
        layoutStore.setActiveTab("chat");
      }
    }));

    return [...base, ...geminiModels, ...localModels, ...temuModels];
  }, [models, pendingTotal, readOnlyMode]);

  const filtered = useMemo(() => {
    return items
      .map((item) => ({
        item,
        score: fuzzyScore(query, `${item.label} ${item.category} ${item.keywords}`)
      }))
      .filter((x) => x.score >= 0)
      .sort((a, b) => b.score - a.score)
      .map((x) => x.item);
  }, [items, query]);

  if (!open) return null;

  const activeIndex = filtered.length > 0 ? Math.min(selectedIndex, filtered.length - 1) : 0;

  const execute = (item: PaletteItem | undefined) => {
    if (!item) return;
    layoutStore.setCommandPaletteOpen(false);
    item.run();
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      layoutStore.setCommandPaletteOpen(false);
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (filtered.length > 0) {
        setSelectedIndex((prev) => (prev + 1) % filtered.length);
      }
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (filtered.length > 0) {
        setSelectedIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
      }
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      execute(filtered[activeIndex]);
    }
  };

  return (
    <div
      className="command-palette-backdrop"
      data-testid="command-palette"
      role="dialog"
      aria-modal="true"
      aria-label="Command Palette"
      onClick={() => layoutStore.setCommandPaletteOpen(false)}
      onKeyDown={handleKeyDown}
    >
      <div className="command-palette-modal" onClick={(e) => e.stopPropagation()}>
        <div className="command-palette-input-row">
          <Command size={16} aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            className="command-palette-input"
            placeholder="Type a command, view, model, or safety action..."
            aria-label="Command palette search"
            data-testid="command-palette-input"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
          />
          <kbd className="muted-note">Esc</kbd>
        </div>

        <div className="command-palette-list" role="listbox" aria-label="Command results">
          {filtered.length === 0 ? (
            <div className="muted-note">No matching commands.</div>
          ) : (
            filtered.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                role="option"
                aria-selected={idx === activeIndex}
                data-testid={`cmd-item-${item.id}`}
                className={`command-palette-item ${idx === activeIndex ? "selected" : ""}`}
                onClick={() => execute(item)}
              >
                <span>{item.label}</span>
                <span className="command-palette-meta">{item.category}</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
});

CommandPalette.displayName = "CommandPalette";
