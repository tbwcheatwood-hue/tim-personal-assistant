import type React from "react";
import type {
  AllowlistNodeEntry,
  AllowlistServiceEntry,
  GeminiTestResult,
  HomelabAllowlistResponse,
  HotkeyStatus,
  SafetyState,
  SecretStatus,
  SettingsResponse,
  ShortcutCreateResult,
  ShortcutStatus,
  UserSettings,
  VoiceInputDevice
} from "../../types";

export type RunSettingsAction = (fn: () => Promise<void>, okMessage?: string) => Promise<void>;

export interface SettingsViewProps {
  settingsData: SettingsResponse | null;
  safety: SafetyState;
  geminiKeyStatus: SecretStatus | null;
  temuKeyStatus: SecretStatus | null;
  allowlist: HomelabAllowlistResponse | null;
  voiceDevices: VoiceInputDevice[];
  shortcutStatus: ShortcutStatus | null;
  hotkeyStatus?: HotkeyStatus | null;
  onSaveSettings: (patch: Partial<UserSettings>) => Promise<void>;
  onSaveApiKey: (name: "gemini_api_key" | "temu_borg_api_key", value: string) => Promise<void>;
  onClearApiKey: (name: "gemini_api_key" | "temu_borg_api_key") => Promise<void>;
  onTestGeminiKey: (transientKey?: string) => Promise<GeminiTestResult>;
  onSaveAllowlist: (payload: {
    services: Record<string, AllowlistServiceEntry>;
    nodes: Record<string, AllowlistNodeEntry>;
  }) => Promise<void>;
  onRefreshVoiceDevices: () => Promise<void>;
  onToggleSafety: (patch: {
    readOnlyMode?: boolean;
    actionsEnabled?: boolean;
    killSwitch?: boolean;
  }) => Promise<void>;
  onCheckShortcut: () => Promise<ShortcutStatus>;
  onCreateShortcut: (includeDesktop: boolean, overwrite: boolean) => Promise<ShortcutCreateResult>;
  onSetLaunchOnStartup: (enabled: boolean) => Promise<void>;
  onApplyGlobalHotkey?: (hotkey: string) => Promise<HotkeyStatus>;
  onSetMinimizeToTray?: (enabled: boolean) => Promise<boolean>;
  onRunAlertCheck?: () => Promise<void>;
}

export interface SettingsDraftProps {
  current: UserSettings | null;
  setDraft: React.Dispatch<React.SetStateAction<UserSettings | null>>;
  busy: boolean;
  runAction: RunSettingsAction;
  onSaveSettings: (patch: Partial<UserSettings>) => Promise<void>;
}
