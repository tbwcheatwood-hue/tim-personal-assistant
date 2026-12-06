import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { bridgeApi } from "../api";
import { approvalStore } from "../stores/approvalStore";
import { chatStore } from "../stores/chatStore";
import { kayockVoiceStore } from "../stores/kayockVoiceStore";
import { layoutStore } from "../stores/layoutStore";
import { settingsStore } from "../stores/settingsStore";
import { telemetryStore } from "../stores/telemetryStore";
import type { ChatStreamEvent } from "../types";

const mocks = vi.hoisted(() => {
  let chatHandler: ((ev: ChatStreamEvent) => void) | null = null;
  return {
    get chatHandler() {
      return chatHandler;
    },
    set chatHandler(fn: ((ev: ChatStreamEvent) => void) | null) {
      chatHandler = fn;
    },
    getStatus: vi.fn(),
    getModels: vi.fn(),
    getMemoryProposals: vi.fn(),
    getActionApprovals: vi.fn(),
    getSafetyState: vi.fn(),
    updateSafetyState: vi.fn(),
    sendChatMessage: vi.fn(),
    stopChatStream: vi.fn(),
    pickAndStageAttachments: vi.fn(),
    stageDroppedAttachments: vi.fn(),
    stagePastedAttachment: vi.fn(),
    getAttachmentPreview: vi.fn(),
    removeAttachment: vi.fn(),
    clearAttachments: vi.fn(),
    decideMemoryProposal: vi.fn(),
    approveAndExecuteAction: vi.fn(),
    rejectAction: vi.fn(),
    cancelAction: vi.fn(),
    restartBridge: vi.fn(),
    getVoiceStatus: vi.fn(),
    voiceSttStart: vi.fn(),
    voiceSttStop: vi.fn(),
    voiceTtsPreview: vi.fn(),
    voiceTtsPlay: vi.fn(),
    voiceTtsStop: vi.fn(),
    updateVoiceSettings: vi.fn(),
    getSettings: vi.fn(),
    updateSettings: vi.fn(),
    getApiKeyStatus: vi.fn(),
    setApiKey: vi.fn(),
    clearApiKey: vi.fn(),
    testGeminiConnection: vi.fn(),
    getHomelabAllowlist: vi.fn(),
    saveHomelabAllowlist: vi.fn(),
    getVoiceDevices: vi.fn(),
    getKayockVoiceStatus: vi.fn(),
    listKayockVoices: vi.fn(),
    testKayockVoiceConnection: vi.fn(),
    kayockVoicePreviewSpeak: vi.fn(),
    checkShortcutStatus: vi.fn(),
    createDesktopShortcut: vi.fn(),
    setLaunchOnStartup: vi.fn(),
    listThreads: vi.fn(),
    createThread: vi.fn(),
    getThread: vi.fn(),
    updateThread: vi.fn(),
    deleteThread: vi.fn(),
    exportThread: vi.fn(),
    getCalendarOverview: vi.fn(),
    getHomelabOverview: vi.fn(),
    getMemoryRecords: vi.fn(),
    proposeMemory: vi.fn(),
    previewAction: vi.fn(),
    getGlobalHotkeyStatus: vi.fn(),
    updateGlobalHotkey: vi.fn(),
    setMinimizeToTray: vi.fn(),
    toggleQuickSummon: vi.fn(),
    hideQuickSummon: vi.fn(),
    expandQuickSummonToMain: vi.fn(),
    sendDesktopNotification: vi.fn(),
    checkAlerts: vi.fn(),
    getDailyBriefing: vi.fn()
  };
});

vi.mock("../api", () => ({
  bridgeApi: {
    getStatus: mocks.getStatus,
    getModels: mocks.getModels,
    getMemoryProposals: mocks.getMemoryProposals,
    getActionApprovals: mocks.getActionApprovals,
    getSafetyState: mocks.getSafetyState,
    updateSafetyState: mocks.updateSafetyState,
    sendChatMessage: mocks.sendChatMessage,
    stopChatStream: mocks.stopChatStream,
    pickAndStageAttachments: mocks.pickAndStageAttachments,
    stageDroppedAttachments: mocks.stageDroppedAttachments,
    stagePastedAttachment: mocks.stagePastedAttachment,
    getAttachmentPreview: mocks.getAttachmentPreview,
    removeAttachment: mocks.removeAttachment,
    clearAttachments: mocks.clearAttachments,
    decideMemoryProposal: mocks.decideMemoryProposal,
    approveAndExecuteAction: mocks.approveAndExecuteAction,
    rejectAction: mocks.rejectAction,
    cancelAction: mocks.cancelAction,
    restartBridge: mocks.restartBridge,
    getVoiceStatus: mocks.getVoiceStatus,
    voiceSttStart: mocks.voiceSttStart,
    voiceSttStop: mocks.voiceSttStop,
    voiceTtsPreview: mocks.voiceTtsPreview,
    voiceTtsPlay: mocks.voiceTtsPlay,
    voiceTtsStop: mocks.voiceTtsStop,
    updateVoiceSettings: mocks.updateVoiceSettings,
    getSettings: mocks.getSettings,
    updateSettings: mocks.updateSettings,
    getApiKeyStatus: mocks.getApiKeyStatus,
    setApiKey: mocks.setApiKey,
    clearApiKey: mocks.clearApiKey,
    testGeminiConnection: mocks.testGeminiConnection,
    getHomelabAllowlist: mocks.getHomelabAllowlist,
    saveHomelabAllowlist: mocks.saveHomelabAllowlist,
    getVoiceDevices: mocks.getVoiceDevices,
    getKayockVoiceStatus: mocks.getKayockVoiceStatus,
    listKayockVoices: mocks.listKayockVoices,
    testKayockVoiceConnection: mocks.testKayockVoiceConnection,
    kayockVoicePreviewSpeak: mocks.kayockVoicePreviewSpeak,
    checkShortcutStatus: mocks.checkShortcutStatus,
    createDesktopShortcut: mocks.createDesktopShortcut,
    setLaunchOnStartup: mocks.setLaunchOnStartup,
    listThreads: mocks.listThreads,
    createThread: mocks.createThread,
    getThread: mocks.getThread,
    updateThread: mocks.updateThread,
    deleteThread: mocks.deleteThread,
    exportThread: mocks.exportThread,
    getCalendarOverview: mocks.getCalendarOverview,
    getHomelabOverview: mocks.getHomelabOverview,
    getMemoryRecords: mocks.getMemoryRecords,
    proposeMemory: mocks.proposeMemory,
    previewAction: mocks.previewAction,
    getGlobalHotkeyStatus: mocks.getGlobalHotkeyStatus,
    updateGlobalHotkey: mocks.updateGlobalHotkey,
    setMinimizeToTray: mocks.setMinimizeToTray,
    toggleQuickSummon: mocks.toggleQuickSummon,
    hideQuickSummon: mocks.hideQuickSummon,
    expandQuickSummonToMain: mocks.expandQuickSummonToMain,
    sendDesktopNotification: mocks.sendDesktopNotification,
    checkAlerts: mocks.checkAlerts,
    getDailyBriefing: mocks.getDailyBriefing,
    onChatEvent: async (cb: (ev: ChatStreamEvent) => void) => {
      mocks.chatHandler = cb;
      return () => {
        mocks.chatHandler = null;
      };
    },
    onLifecycleEvent: async () => () => {},
    onTrayStateChanged: async () => () => {},
    onQuickSummonExpand: async () => () => {},
    onQuickSummonFocus: async () => () => {}
  }
}));

describe("Tim Personal Assistant Desktop UI", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    layoutStore.reset();
    telemetryStore.reset();
    chatStore.reset();
    approvalStore.reset();
    settingsStore.reset();
    kayockVoiceStore.reset();
    mocks.listThreads.mockResolvedValue({ threads: [], count: 0, query: "" });
    mocks.getGlobalHotkeyStatus.mockResolvedValue({
      hotkey: "Alt+Space",
      registered: true,
      wayland_warning: false,
      error: null
    });
    mocks.updateGlobalHotkey.mockResolvedValue({
      hotkey: "Alt+Space",
      registered: true,
      wayland_warning: false,
      error: null
    });
    mocks.setMinimizeToTray.mockResolvedValue(false);
    mocks.checkAlerts.mockResolvedValue({
      observed_at: "2026-12-06T01:40:00Z",
      read_only: true,
      alerts_enabled: true,
      quiet_hours_active: false,
      active_alerts: [],
      triggered: [],
      briefing_due: false,
      briefing_date: null
    });
    mocks.getSafetyState.mockResolvedValue({
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false
    });
    mocks.getSettings.mockResolvedValue({
      settings: {
        default_provider: "gemini",
        default_gemini_model: "gemini-4-hydrogen",
        lm_studio_base_url: "http://127.0.0.1:1234",
        temu_borg_base_url: "http://127.0.0.1:8080",
        disabled_adapters: [],
        approval_ttl_seconds: 120,
        audit_retention_days: 30,
        audit_max_events: 200,
        voice_input_device: null,
        whisper_model: "base.en",
        stt_hotkey: "Ctrl+Shift+M",
        tts_engine: "auto",
        require_tts_preview: true,
        theme: "dark-high-contrast",
        font_scale: "normal",
        launch_on_startup: false
      },
      safety: { read_only_mode: true, actions_enabled: false, kill_switch: false },
      secrets: {
        gemini: { configured: false, source: "none", masked_hint: null },
        temu_borg: { configured: false, source: "none", masked_hint: null }
      },
      available_adapters: ["lm-studio", "temu-borg", "homelab", "calendar-tasks", "voice"]
    });
    mocks.getApiKeyStatus.mockResolvedValue({
      configured: false,
      source: "none",
      masked_hint: null
    });
    mocks.getHomelabAllowlist.mockResolvedValue({
      path: "/home/user/.config/tim-personal-assistant/homelab_allowlist.json",
      services: {},
      nodes: {},
      maintenance_scripts_count: 0
    });
    mocks.getVoiceDevices.mockResolvedValue({
      devices: [],
      selected: null,
      output_devices: [],
      selected_output: null
    });
    mocks.getKayockVoiceStatus.mockResolvedValue({
      service_id: "kayock-voice",
      status: "healthy",
      mode: "openai_adapter",
      source: "http://127.0.0.1:8768/health",
      observed_at: "2026-12-06T01:40:00Z",
      latency_ms: 4.5,
      simulated: false,
      engines: { kokoro: true, piper: true, rvc: true },
      kokoro_voice_count: 54,
      profiles_count: 7,
      special_voices_count: 0,
      error: null
    });
    mocks.listKayockVoices.mockResolvedValue({
      service_id: "kayock-voice",
      status: "healthy",
      mode: "openai_adapter",
      source: "http://127.0.0.1:8768/v1/voices",
      observed_at: "2026-12-06T01:40:00Z",
      latency_ms: 6.2,
      voices: [
        {
          id: "picard",
          name: "Captain Picard",
          engine: "piper",
          category: "piper",
          lang: "en-US",
          is_rvc: false
        }
      ],
      categories: {
        piper: [
          {
            id: "picard",
            name: "Captain Picard",
            engine: "piper",
            category: "piper",
            lang: "en-US",
            is_rvc: false
          }
        ],
        special_rvc: [],
        profiles: [],
        kokoro: []
      },
      total_count: 1,
      truncated: false,
      error: null
    });
    mocks.checkShortcutStatus.mockResolvedValue({
      platform: "linux",
      app_menu_path: "/home/user/.local/share/applications/tim-assistant.desktop",
      app_menu_exists: false,
      desktop_path: "/home/user/Desktop/tim-assistant.desktop",
      desktop_exists: false
    });
    mocks.getVoiceStatus.mockResolvedValue({
      service_id: "voice",
      status: "healthy",
      stt_engine: "faster-whisper",
      tts_engine: "piper",
      recording: false,
      muted: false,
      tts_consent: false
    });
    mocks.getStatus.mockResolvedValue({
      version: "0.1.0",
      mode: "live",
      read_only_mode: true,
      actions_enabled: false,
      kill_switch_active: false,
      observed_at: "2026-12-05T19:30:00Z",
      adapters: [
        {
          service_id: "lm-studio",
          owner: "local-inference",
          permission_scope: "read-only:health,models",
          indicator: "live",
          status: "healthy",
          source: "http://127.0.0.1:1234/v1/models",
          observed_at: "2026-12-05T19:30:00Z",
          latency_ms: 4.2,
          last_error: null,
          loaded_models: ["qwen3.5-9b"],
          loaded_count: 1,
          total_models: 14
        }
      ],
      tool_permissions: [{ tool: "bridge_capabilities", scope: "read-only", enabled: true }],
      audit_events: [
        {
          timestamp: "2026-12-05T19:30:00Z",
          event_type: "desktop_api.start",
          outcome: "listening",
          actor: "system",
          details: {}
        }
      ],
      pending_memory_count: 1,
      pending_action_count: 1
    });
    mocks.getModels.mockResolvedValue({
      gemini: {
        configured: true,
        source: "env:GEMINI_API_KEY",
        default_model: "gemini-4-hydrogen",
        models: [
          {
            id: "gemini-4-hydrogen",
            provider: "gemini",
            default: true,
            configured: true
          }
        ]
      },
      lm_studio: {
        status: "healthy",
        error: null,
        loaded_models: [{ id: "qwen3.5-9b", state: "loaded" }],
        available_models: [{ id: "qwen3.5-9b", state: "loaded" }]
      }
    });
    mocks.getMemoryProposals.mockResolvedValue({
      count: 1,
      proposals: [
        {
          proposal_id: "prop_abc123",
          namespace: "lab",
          operation: "update",
          record_id: "mem_1",
          key: "gpu",
          value: "2x RTX 3050",
          current_value: "1x RTX 3050",
          source: "assistant",
          reason: "Verified hardware",
          status: "pending",
          proposed_at: "2026-12-05T19:30:00Z",
          decided_at: null,
          decided_by: null,
          decision_note: null
        }
      ]
    });
    mocks.getActionApprovals.mockResolvedValue({
      count: 1,
      approvals: [
        {
          approval_id: "apr_xyz789",
          action_name: "bounded_text_preview",
          args_hash: "deadbeef1234567890",
          args: { text: "hello", label: "demo" },
          actor_id: "assistant",
          status: "pending",
          is_expired: false,
          created_at: "2026-12-05T19:30:00Z",
          expires_at: "2026-12-05T19:35:00Z",
          approved_by: null,
          approved_at: null,
          consumed_at: null
        }
      ]
    });
  });

  it("renders streaming chat with tool call transparency and switches tabs", async () => {
    mocks.sendChatMessage.mockImplementation(async ({ requestId }: { requestId: string }) => {
      mocks.chatHandler?.({
        request_id: requestId,
        type: "tool_call",
        call_id: "c1",
        name: "service_status",
        arguments: { service_id: "lm-studio" }
      });
      mocks.chatHandler?.({
        request_id: requestId,
        type: "tool_result",
        call_id: "c1",
        name: "service_status",
        result: { status: "healthy" },
        untrusted_data: true
      });
      mocks.chatHandler?.({
        request_id: requestId,
        type: "text_delta",
        text: "LM Studio is healthy."
      });
      mocks.chatHandler?.({
        request_id: requestId,
        type: "done"
      });
    });

    render(<App />);
    await waitFor(() => expect(screen.getByTestId("pending-badge")).toHaveTextContent("2"));

    const input = screen.getByLabelText("Message input");
    fireEvent.change(input, { target: { value: "Check LM Studio" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => {
      expect(screen.getByText("LM Studio is healthy.")).toBeInTheDocument();
      expect(screen.getByText("service_status")).toBeInTheDocument();
      expect(screen.getByText("untrusted_data")).toBeInTheDocument();
    });

    // Switch to Approvals tab and verify diff + locked action controls
    fireEvent.click(screen.getByRole("button", { name: /Approvals/ }));
    await waitFor(() => {
      expect(screen.getByText("1x RTX 3050")).toBeInTheDocument();
      expect(screen.getByText("2x RTX 3050")).toBeInTheDocument();
      expect(screen.getByTestId("actions-locked-banner")).toBeInTheDocument();
    });

    // Approve memory proposal
    mocks.decideMemoryProposal.mockResolvedValue({ status: "approved" });
    fireEvent.click(screen.getByRole("button", { name: "Approve Write" }));
    await waitFor(() => {
      expect(mocks.decideMemoryProposal).toHaveBeenCalledWith({
        proposalId: "prop_abc123",
        decision: "approve",
        decisionNote: ""
      });
    });

    // Switch to Observability tab and verify live adapter indicator
    fireEvent.click(screen.getByRole("button", { name: "Observability" }));
    await waitFor(() => {
      expect(screen.getByText("qwen3.5-9b", { exact: false })).toBeInTheDocument();
      expect(screen.getByText("desktop_api.start")).toBeInTheDocument();
    });
  });

  it("toggles kill switch via SafetyBar", async () => {
    mocks.updateSafetyState.mockResolvedValue({
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: true
    });
    render(<App />);
    const killBtn = await screen.findByTestId("toggle-kill-switch");
    fireEvent.click(killBtn);
    await waitFor(() => {
      expect(mocks.updateSafetyState).toHaveBeenCalledWith({
        readOnlyMode: undefined,
        actionsEnabled: undefined,
        killSwitch: true
      });
    });
  });

  it("supports STT draft population and Stage 05 TTS preview-first controls", async () => {
    mocks.voiceSttStart.mockResolvedValue({ recording: true });
    mocks.voiceSttStop.mockResolvedValue({
      status: "ok",
      text: "Check homelab metrics",
      speech_detected: true,
      untrusted_data: true
    });
    mocks.voiceTtsPreview.mockResolvedValue({
      preview_id: "tts_123",
      text: "Hello from assistant",
      char_count: 21,
      engine: "piper",
      status: "preview_ready",
      playback_allowed: false,
      consent_required: true
    });
    mocks.voiceTtsPlay.mockResolvedValue({ played: true, status: "played" });
    mocks.voiceTtsStop.mockResolvedValue({ stopped: true, muted: false });

    mocks.sendChatMessage.mockImplementation(async ({ requestId }: { requestId: string }) => {
      mocks.chatHandler?.({
        request_id: requestId,
        type: "text_delta",
        text: "Hello from assistant"
      });
      mocks.chatHandler?.({ request_id: requestId, type: "done" });
    });

    render(<App />);
    const micBtn = await screen.findByTestId("voice-mic-btn");
    fireEvent.click(micBtn);
    await waitFor(() => expect(mocks.voiceSttStart).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId("voice-mic-btn"));
    await waitFor(() => {
      expect(screen.getByLabelText("Message input")).toHaveValue("Check homelab metrics");
    });
    expect(mocks.sendChatMessage).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByText("Hello from assistant")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Preview Speech" }));
    await waitFor(() => expect(screen.getByTestId("tts-preview-card")).toBeInTheDocument());
    expect(mocks.voiceTtsPlay).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("tts-play-btn"));
    await waitFor(() => expect(mocks.voiceTtsPlay).toHaveBeenCalledWith("tts_123", true));

    fireEvent.click(screen.getByTestId("voice-stop-btn"));
    await waitFor(() => expect(mocks.voiceTtsStop).toHaveBeenCalledWith(false));
  });

  it("handles approved actions dismiss controls and unmounts cleanly on delayed listeners", async () => {
    mocks.getActionApprovals.mockResolvedValue({
      approvals: [
        {
          approval_id: "apr_stuck",
          action_name: "bounded_text_preview",
          args_hash: "deadbeef1234567890",
          args: { label: "note", text: "stuck" },
          actor_id: "assistant",
          status: "approved",
          is_expired: false,
          created_at: "2026-12-05T10:00:00Z",
          expires_at: "2099-12-05T10:02:00Z"
        }
      ],
      count: 1
    });

    const unlistenSpy = vi.fn();
    let resolveDelayed!: (fn: () => void) => void;
    vi.spyOn(bridgeApi, "onChatEvent").mockReturnValueOnce(
      new Promise<() => void>((resolve) => {
        resolveDelayed = resolve;
      })
    );

    const { unmount } = render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /Approvals/ }));
    const card = await screen.findByTestId("action-approval-apr_stuck");
    expect(card).toHaveTextContent("approved");
    expect(card).toHaveTextContent("Reject");
    expect(card).toHaveTextContent("Cancel");
    expect(card).not.toHaveTextContent("Approve Once");

    unmount();
    resolveDelayed(unlistenSpy);
    await waitFor(() => expect(unlistenSpy).toHaveBeenCalledTimes(1));
  });

  it("manages Settings tabs, masked API keys, adapter toggles, and shortcut overwrite confirmation", async () => {
    mocks.setApiKey.mockResolvedValue({
      name: "gemini_api_key",
      configured: true,
      source: "keyring",
      masked_hint: "...9999"
    });
    mocks.testGeminiConnection.mockResolvedValue({
      ok: true,
      status: "connected",
      latency_ms: 42.1,
      error: null
    });
    mocks.clearApiKey.mockResolvedValue({
      name: "gemini_api_key",
      configured: false,
      source: "none",
      masked_hint: null
    });
    mocks.updateSettings.mockResolvedValue({
      settings: {
        default_provider: "gemini",
        default_gemini_model: "gemini-4-hydrogen",
        lm_studio_base_url: "http://127.0.0.1:1234",
        temu_borg_base_url: "http://127.0.0.1:8080",
        disabled_adapters: ["voice"],
        approval_ttl_seconds: 120,
        audit_retention_days: 30,
        audit_max_events: 200,
        voice_input_device: null,
        whisper_model: "base.en",
        stt_hotkey: "Ctrl+Shift+M",
        tts_engine: "auto",
        require_tts_preview: true,
        theme: "dark-high-contrast",
        font_scale: "normal",
        launch_on_startup: false
      },
      safety: { read_only_mode: true, actions_enabled: false, kill_switch: false },
      secrets: {
        gemini: { configured: false, source: "none", masked_hint: null },
        temu_borg: { configured: false, source: "none", masked_hint: null }
      },
      available_adapters: ["lm-studio", "temu-borg", "homelab", "calendar-tasks", "voice"]
    });
    mocks.createDesktopShortcut
      .mockResolvedValueOnce({
        created: false,
        needs_confirmation: true,
        existing_paths: ["/home/user/.local/share/applications/tim-assistant.desktop"],
        written_paths: [],
        message: "Confirmation required"
      })
      .mockResolvedValueOnce({
        created: true,
        needs_confirmation: false,
        existing_paths: [],
        written_paths: ["/home/user/.local/share/applications/tim-assistant.desktop"],
        message: "Shortcut repaired"
      });

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    await waitFor(() => expect(screen.getByTestId("settings-view")).toBeInTheDocument());

    const keyInput = screen.getByTestId("gemini-api-key-input");
    expect(keyInput).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByTestId("toggle-gemini-key-vis"));
    expect(keyInput).toHaveAttribute("type", "text");

    fireEvent.change(keyInput, { target: { value: "AIzaFakeSecretKey9999" } });
    fireEvent.click(screen.getByTestId("save-gemini-key-btn"));
    await waitFor(() => expect(mocks.setApiKey).toHaveBeenCalledWith("gemini_api_key", "AIzaFakeSecretKey9999"));
    expect(keyInput).toHaveValue("");

    fireEvent.click(screen.getByTestId("test-gemini-key-btn"));
    await waitFor(() => expect(screen.getByTestId("gemini-test-result")).toHaveTextContent("connected"));

    fireEvent.click(screen.getByTestId("clear-gemini-key-btn"));
    await waitFor(() => expect(mocks.clearApiKey).toHaveBeenCalledWith("gemini_api_key"));

    // Adapters & Homelab section
    fireEvent.click(screen.getByTestId("settings-subtab-adapters"));
    fireEvent.click(screen.getByTestId("adapter-toggle-voice"));
    fireEvent.click(screen.getByTestId("save-adapters-btn"));
    await waitFor(() =>
      expect(mocks.updateSettings).toHaveBeenCalledWith({ disabled_adapters: ["voice"] })
    );

    // Appearance & System -> Shortcut overwrite prompt
    fireEvent.click(screen.getByTestId("settings-subtab-system"));
    fireEvent.click(screen.getByTestId("create-shortcut-btn"));
    await waitFor(() => expect(screen.getByTestId("shortcut-overwrite-confirm")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("confirm-overwrite-shortcut-btn"));
    await waitFor(() =>
      expect(mocks.createDesktopShortcut).toHaveBeenLastCalledWith({
        includeDesktop: true,
        overwrite: true
      })
    );
  });
});
