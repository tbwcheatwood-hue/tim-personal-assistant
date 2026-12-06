import { useSyncExternalStore } from "react";
import { setWindowDecorations } from "../windowChrome";

export type ThemePreset = "lavender-olive-copper" | "copper-slate" | "high-contrast-mono";
export type UiScale = 90 | 100 | 115 | 130;
export type ActiveTab =
  | "chat"
  | "calendar"
  | "homelab"
  | "memory"
  | "vault"
  | "approvals"
  | "observability"
  | "settings";
export type InspectorTab = "approvals" | "traces" | "telemetry";
export type SettingsSection =
  | "api"
  | "adapters"
  | "mcp-hub"
  | "security"
  | "voice"
  | "kayock-voice"
  | "system";

export const UI_PREFS_STORAGE_KEY = "tim_assistant_ui_prefs_v1";

export const DEFAULT_RAIL_WIDTH = 224;
export const DEFAULT_INSPECTOR_WIDTH = 340;
export const MIN_RAIL_WIDTH = 170;
export const MAX_RAIL_WIDTH = 340;
export const MIN_INSPECTOR_WIDTH = 260;
export const MAX_INSPECTOR_WIDTH = 520;

export interface LayoutState {
  theme: ThemePreset;
  uiScale: UiScale;
  railWidth: number;
  inspectorWidth: number;
  inspectorCollapsed: boolean;
  threadsSidebarCollapsed: boolean;
  customTitlebar: boolean;
  activeTab: ActiveTab;
  inspectorTab: InspectorTab;
  settingsSection: SettingsSection;
  commandPaletteOpen: boolean;
}

interface PersistedUiPrefs {
  theme?: ThemePreset;
  uiScale?: UiScale;
  railWidth?: number;
  inspectorWidth?: number;
  inspectorCollapsed?: boolean;
  threadsSidebarCollapsed?: boolean;
  customTitlebar?: boolean;
}

const VALID_THEMES = new Set<ThemePreset>([
  "lavender-olive-copper",
  "copper-slate",
  "high-contrast-mono"
]);
const VALID_SCALES = new Set<UiScale>([90, 100, 115, 130]);

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, Math.round(value)));
}

function loadPersistedPrefs(): PersistedUiPrefs {
  if (typeof window === "undefined" || !window.localStorage) return {};
  try {
    const raw = window.localStorage.getItem(UI_PREFS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const prefs: PersistedUiPrefs = {};
    if (typeof parsed.theme === "string" && VALID_THEMES.has(parsed.theme as ThemePreset)) {
      prefs.theme = parsed.theme as ThemePreset;
    }
    if (typeof parsed.uiScale === "number" && VALID_SCALES.has(parsed.uiScale as UiScale)) {
      prefs.uiScale = parsed.uiScale as UiScale;
    }
    if (typeof parsed.railWidth === "number") {
      prefs.railWidth = clamp(parsed.railWidth, MIN_RAIL_WIDTH, MAX_RAIL_WIDTH);
    }
    if (typeof parsed.inspectorWidth === "number") {
      prefs.inspectorWidth = clamp(parsed.inspectorWidth, MIN_INSPECTOR_WIDTH, MAX_INSPECTOR_WIDTH);
    }
    if (typeof parsed.inspectorCollapsed === "boolean") {
      prefs.inspectorCollapsed = parsed.inspectorCollapsed;
    }
    if (typeof parsed.threadsSidebarCollapsed === "boolean") {
      prefs.threadsSidebarCollapsed = parsed.threadsSidebarCollapsed;
    }
    if (typeof parsed.customTitlebar === "boolean") {
      prefs.customTitlebar = parsed.customTitlebar;
    }
    return prefs;
  } catch {
    return {};
  }
}

function buildInitialState(): LayoutState {
  const prefs = loadPersistedPrefs();
  return {
    theme: prefs.theme ?? "lavender-olive-copper",
    uiScale: prefs.uiScale ?? 100,
    railWidth: prefs.railWidth ?? DEFAULT_RAIL_WIDTH,
    inspectorWidth: prefs.inspectorWidth ?? DEFAULT_INSPECTOR_WIDTH,
    inspectorCollapsed: prefs.inspectorCollapsed ?? false,
    threadsSidebarCollapsed: prefs.threadsSidebarCollapsed ?? false,
    customTitlebar: prefs.customTitlebar ?? true,
    activeTab: "chat",
    inspectorTab: "telemetry",
    settingsSection: "api",
    commandPaletteOpen: false
  };
}

function applyDocumentTokens(next: LayoutState): void {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = next.theme;
  document.documentElement.dataset.scale = String(next.uiScale);
}

function persistPrefs(next: LayoutState): void {
  if (typeof window === "undefined" || !window.localStorage) return;
  try {
    const payload: PersistedUiPrefs = {
      theme: next.theme,
      uiScale: next.uiScale,
      railWidth: next.railWidth,
      inspectorWidth: next.inspectorWidth,
      inspectorCollapsed: next.inspectorCollapsed,
      threadsSidebarCollapsed: next.threadsSidebarCollapsed,
      customTitlebar: next.customTitlebar
    };
    window.localStorage.setItem(UI_PREFS_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // Ignore storage quota / disabled storage errors.
  }
}

let state: LayoutState = buildInitialState();
applyDocumentTokens(state);

const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<LayoutState>, persist = true): void {
  const next: LayoutState = { ...state, ...patch };
  state = next;
  applyDocumentTokens(next);
  if (persist) {
    persistPrefs(next);
  }
  emit();
}

export const layoutStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): LayoutState {
    return state;
  },

  setTheme(theme: ThemePreset): void {
    if (!VALID_THEMES.has(theme) || state.theme === theme) return;
    updateState({ theme });
  },

  setUiScale(uiScale: UiScale): void {
    if (!VALID_SCALES.has(uiScale) || state.uiScale === uiScale) return;
    updateState({ uiScale });
  },

  setRailWidth(width: number): void {
    const clamped = clamp(width, MIN_RAIL_WIDTH, MAX_RAIL_WIDTH);
    if (state.railWidth === clamped) return;
    updateState({ railWidth: clamped });
  },

  setInspectorWidth(width: number): void {
    const clamped = clamp(width, MIN_INSPECTOR_WIDTH, MAX_INSPECTOR_WIDTH);
    if (state.inspectorWidth === clamped) return;
    updateState({ inspectorWidth: clamped });
  },

  toggleInspector(): void {
    updateState({ inspectorCollapsed: !state.inspectorCollapsed });
  },

  setInspectorCollapsed(collapsed: boolean): void {
    if (state.inspectorCollapsed === collapsed) return;
    updateState({ inspectorCollapsed: collapsed });
  },

  toggleThreadsSidebar(): void {
    updateState({ threadsSidebarCollapsed: !state.threadsSidebarCollapsed });
  },

  setCustomTitlebar(enabled: boolean): void {
    if (state.customTitlebar === enabled) return;
    updateState({ customTitlebar: enabled });
    void setWindowDecorations(!enabled);
  },

  syncWindowChrome(): void {
    void setWindowDecorations(!state.customTitlebar);
  },

  setActiveTab(activeTab: ActiveTab): void {
    if (state.activeTab === activeTab) return;
    updateState({ activeTab }, false);
  },

  setInspectorTab(inspectorTab: InspectorTab): void {
    if (state.inspectorTab === inspectorTab) return;
    updateState({ inspectorTab, inspectorCollapsed: false });
  },

  setSettingsSection(settingsSection: SettingsSection): void {
    if (state.settingsSection === settingsSection) return;
    updateState({ settingsSection }, false);
  },

  openKayockVoiceOptions(): void {
    updateState({ activeTab: "settings", settingsSection: "kayock-voice" }, false);
  },

  setCommandPaletteOpen(commandPaletteOpen: boolean): void {
    if (state.commandPaletteOpen === commandPaletteOpen) return;
    updateState({ commandPaletteOpen }, false);
  },

  toggleCommandPalette(): void {
    updateState({ commandPaletteOpen: !state.commandPaletteOpen }, false);
  },

  resetLayout(): void {
    updateState({
      railWidth: DEFAULT_RAIL_WIDTH,
      inspectorWidth: DEFAULT_INSPECTOR_WIDTH,
      inspectorCollapsed: false
    });
  },

  reset(): void {
    state = buildInitialState();
    applyDocumentTokens(state);
    emit();
  }
};

export function useLayoutSelector<T>(selector: (s: LayoutState) => T): T {
  return useSyncExternalStore(
    layoutStore.subscribe,
    () => selector(layoutStore.getSnapshot()),
    () => selector(layoutStore.getSnapshot())
  );
}
