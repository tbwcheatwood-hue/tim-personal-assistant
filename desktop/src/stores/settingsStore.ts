import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import {
  AllowlistNodeEntry,
  AllowlistServiceEntry,
  HomelabAllowlistResponse,
  HotkeyStatus,
  SecretStatus,
  SettingsResponse,
  ShortcutStatus,
  UserSettings,
  VoiceInputDevice
} from "../types";
import { chatStore } from "./chatStore";
import { kayockVoiceStore } from "./kayockVoiceStore";
import { telemetryStore } from "./telemetryStore";

export interface SettingsStoreState {
  settingsData: SettingsResponse | null;
  geminiKeyStatus: SecretStatus | null;
  temuKeyStatus: SecretStatus | null;
  allowlist: HomelabAllowlistResponse | null;
  voiceDevices: VoiceInputDevice[];
  shortcutStatus: ShortcutStatus | null;
  hotkeyStatus: HotkeyStatus | null;
}

function createDefaultState(): SettingsStoreState {
  return {
    settingsData: null,
    geminiKeyStatus: null,
    temuKeyStatus: null,
    allowlist: null,
    voiceDevices: [],
    shortcutStatus: null,
    hotkeyStatus: null
  };
}

let state: SettingsStoreState = createDefaultState();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<SettingsStoreState>): void {
  state = { ...state, ...patch };
  emit();
}

export const settingsStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): SettingsStoreState {
    return state;
  },

  async refreshSettings(): Promise<void> {
    try {
      const [cfgRes, gKey, tKey, allowRes, devRes] = await Promise.all([
        bridgeApi.getSettings(),
        bridgeApi.getApiKeyStatus("gemini_api_key").catch(() => null),
        bridgeApi.getApiKeyStatus("temu_borg_api_key").catch(() => null),
        bridgeApi.getHomelabAllowlist().catch(() => null),
        bridgeApi.getVoiceDevices().catch(() => null)
      ]);
      updateState({
        settingsData: cfgRes,
        geminiKeyStatus: gKey ?? cfgRes.secrets.gemini,
        temuKeyStatus: tKey ?? cfgRes.secrets.temu_borg,
        allowlist: allowRes ?? state.allowlist,
        voiceDevices: devRes ? devRes.devices : state.voiceDevices
      });
      if (devRes?.output_devices) {
        kayockVoiceStore.setOutputDevices(devRes.output_devices);
      }
      if (typeof cfgRes.settings.minimize_to_tray === "boolean") {
        void bridgeApi.setMinimizeToTray?.(cfgRes.settings.minimize_to_tray).catch(() => {});
      }
      if (cfgRes.settings.quick_summon_hotkey) {
        void bridgeApi
          .updateGlobalHotkey?.(cfgRes.settings.quick_summon_hotkey)
          .then((hk) => {
            if (hk) updateState({ hotkeyStatus: hk });
          })
          .catch(() => {});
      }
      const provider = cfgRes.settings.default_provider;
      const snap = chatStore.getSnapshot();
      if (provider === "gemini") {
        chatStore.selectModel("gemini", cfgRes.settings.default_gemini_model);
      } else if (snap.provider !== provider) {
        chatStore.selectModel(provider, snap.model);
      }
      void chatStore.refreshModels();
    } catch {
      // Optional initial settings check.
    }
  },

  async saveSettings(patch: Partial<UserSettings>): Promise<void> {
    const updated = await bridgeApi.updateSettings(patch);
    updateState({ settingsData: updated });
    await Promise.all([
      telemetryStore.refreshStatus(),
      chatStore.refreshModels(),
      kayockVoiceStore.refreshAll()
    ]);
  },

  async saveApiKey(
    name: "gemini_api_key" | "temu_borg_api_key",
    value: string
  ): Promise<void> {
    const sec = await bridgeApi.setApiKey(name, value);
    if (name === "gemini_api_key") {
      updateState({ geminiKeyStatus: sec });
    } else {
      updateState({ temuKeyStatus: sec });
    }
    await Promise.all([chatStore.refreshModels(), this.refreshSettings()]);
  },

  async clearApiKey(name: "gemini_api_key" | "temu_borg_api_key"): Promise<void> {
    const sec = await bridgeApi.clearApiKey(name);
    if (name === "gemini_api_key") {
      updateState({ geminiKeyStatus: sec });
    } else {
      updateState({ temuKeyStatus: sec });
    }
    await Promise.all([chatStore.refreshModels(), this.refreshSettings()]);
  },

  async saveAllowlist(payload: {
    services: Record<string, AllowlistServiceEntry>;
    nodes: Record<string, AllowlistNodeEntry>;
  }): Promise<void> {
    const res = await bridgeApi.saveHomelabAllowlist(payload);
    updateState({ allowlist: res });
  },

  async refreshVoiceDevices(): Promise<void> {
    const res = await bridgeApi.getVoiceDevices();
    updateState({ voiceDevices: res.devices });
    if (res.output_devices) {
      kayockVoiceStore.setOutputDevices(res.output_devices);
    }
  },

  async checkShortcutStatus(): Promise<ShortcutStatus> {
    const st = await bridgeApi.checkShortcutStatus();
    updateState({ shortcutStatus: st });
    return st;
  },

  async refreshHotkeyStatus(): Promise<HotkeyStatus | null> {
    try {
      const hk = await bridgeApi.getGlobalHotkeyStatus();
      updateState({ hotkeyStatus: hk });
      return hk;
    } catch {
      return null;
    }
  },

  async applyGlobalHotkey(hotkey: string): Promise<HotkeyStatus> {
    const hk = await bridgeApi.updateGlobalHotkey(hotkey);
    updateState({ hotkeyStatus: hk });
    return hk;
  },

  reset(): void {
    state = createDefaultState();
    emit();
  }
};

export function useSettingsSelector<T>(selector: (s: SettingsStoreState) => T): T {
  return useSyncExternalStore(
    settingsStore.subscribe,
    () => selector(settingsStore.getSnapshot()),
    () => selector(settingsStore.getSnapshot())
  );
}
