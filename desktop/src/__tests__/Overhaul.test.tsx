import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { ChatComposer } from "../components/ChatComposer";
import { MessageList } from "../components/MessageList";
import { TelemetryHeader } from "../components/TelemetryHeader";
import { approvalStore } from "../stores/approvalStore";
import { chatStore } from "../stores/chatStore";
import { kayockVoiceStore } from "../stores/kayockVoiceStore";
import {
  DEFAULT_INSPECTOR_WIDTH,
  DEFAULT_RAIL_WIDTH,
  layoutStore,
  UI_PREFS_STORAGE_KEY
} from "../stores/layoutStore";
import { settingsStore } from "../stores/settingsStore";
import { telemetryStore } from "../stores/telemetryStore";

const mocks = vi.hoisted(() => ({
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
}));

vi.mock("../api", () => ({
  bridgeApi: {
    ...mocks,
    onChatEvent: async () => () => {},
    onLifecycleEvent: async () => () => {},
    onTrayStateChanged: async () => () => {},
    onQuickSummonExpand: async () => () => {},
    onQuickSummonFocus: async () => () => {}
  }
}));

function makeStatus(latencyMs: number, borgIndicator: "live" | "unavailable" = "live") {
  return {
    version: "0.2.0",
    mode: "live",
    read_only_mode: true,
    actions_enabled: false,
    kill_switch_active: false,
    observed_at: `2026-12-06T01:00:${String(Math.floor(latencyMs) % 60).padStart(2, "0")}Z`,
    adapters: [
      {
        service_id: "lm-studio",
        owner: "local-inference",
        permission_scope: "read-only",
        indicator: "unavailable" as const,
        status: "offline",
        source: "http://127.0.0.1:1234/v1/models",
        observed_at: "2026-12-06T01:00:00Z",
        latency_ms: latencyMs,
        last_error: "Connection refused",
        loaded_models: [],
        loaded_count: 0,
        total_models: 0
      },
      {
        service_id: "temu-borg",
        owner: "swarm-gateway",
        permission_scope: "read-only",
        indicator: borgIndicator,
        status: borgIndicator === "live" ? "healthy" : "offline",
        source: "http://127.0.0.1:8080/health",
        observed_at: "2026-12-06T01:00:00Z",
        latency_ms: latencyMs,
        last_error: borgIndicator === "unavailable" ? "Connection refused" : null,
        loaded_models: [],
        loaded_count: 0,
        total_models: 0
      }
    ],
    tool_permissions: [{ tool: "temu_borg_status", scope: "read-only", enabled: true }],
    audit_events: [],
    pending_memory_count: 0,
    pending_action_count: 2
  };
}

describe("UI & UX Overhaul Requirements", () => {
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
    mocks.getStatus.mockResolvedValue(makeStatus(5.0, "live"));
    mocks.getModels.mockResolvedValue({
      gemini: {
        configured: true,
        source: "keyring",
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
        status: "unavailable",
        error: "Connection refused",
        loaded_models: [],
        available_models: []
      }
    });
    mocks.getMemoryProposals.mockResolvedValue({ count: 0, proposals: [] });
    mocks.getActionApprovals.mockResolvedValue({
      count: 2,
      approvals: [
        {
          approval_id: "apr_live_1",
          action_name: "bounded_text_preview",
          args_hash: "abcdef0123456789",
          args: { label: "diag", text: "ok" },
          actor_id: "assistant",
          status: "pending",
          is_expired: false,
          created_at: "2026-12-06T01:00:00Z",
          expires_at: "2099-12-06T01:05:00Z",
          approved_by: null,
          approved_at: null,
          consumed_at: null
        },
        {
          approval_id: "apr_exp_2",
          action_name: "bounded_text_preview",
          args_hash: "1234567890abcdef",
          args: { label: "stale", text: "expired" },
          actor_id: "assistant",
          status: "pending",
          is_expired: true,
          created_at: "2026-12-05T01:00:00Z",
          expires_at: "2026-12-05T01:02:00Z",
          approved_by: null,
          approved_at: null,
          consumed_at: null
        }
      ]
    });
    mocks.getVoiceStatus.mockResolvedValue({
      service_id: "voice",
      status: "healthy",
      recording: false,
      muted: false,
      tts_consent: false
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
        gemini: { configured: true, source: "keyring", masked_hint: "...1234" },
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
      path: "/tmp/allow.json",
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
      latency_ms: 4.1,
      engines: { kokoro: true, piper: true, rvc: true },
      kokoro_voice_count: 54,
      profiles_count: 7,
      special_voices_count: 2,
      rvc_memory_safe: {
        rvc_cuda_graph_disabled: true,
        rvc_memory_safe_dropin_path: "/etc/systemd/system/kayock-voice.service.d/rvc-memory-safe.conf",
        rvc_memory_safe_dropin_exists: true,
        voice_config_path: "/opt/kayock-voice/kokoro/voice-config.json",
        voice_config_exists: true,
        special_voices_path: "/opt/kayock-voice/special-voices/special-voices.json",
        special_voices_exists: false
      },
      error: null
    });
    mocks.listKayockVoices.mockResolvedValue({
      service_id: "kayock-voice",
      status: "healthy",
      mode: "openai_adapter",
      source: "http://127.0.0.1:8768/v1/voices",
      observed_at: "2026-12-06T01:40:00Z",
      latency_ms: 5.0,
      voices: [
        {
          id: "picard",
          name: "Captain Picard",
          engine: "piper",
          category: "piper",
          lang: "en-US",
          is_rvc: false
        },
        {
          id: "batman",
          name: "Batman",
          engine: "rvc",
          category: "special_rvc",
          lang: "en-US",
          is_rvc: true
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
        special_rvc: [
          {
            id: "batman",
            name: "Batman",
            engine: "rvc",
            category: "special_rvc",
            lang: "en-US",
            is_rvc: true
          }
        ],
        profiles: [],
        kokoro: []
      },
      total_count: 2,
      truncated: false,
      error: null
    });
    mocks.testKayockVoiceConnection.mockResolvedValue({
      service_id: "kayock-voice",
      status: "healthy",
      mode: "native",
      source: "https://127.0.0.1:8766/health",
      observed_at: "2026-12-06T01:40:01Z",
      latency_ms: 3.3,
      engines: { kokoro: true, piper: true, rvc: false },
      kokoro_voice_count: 54,
      profiles_count: 7,
      special_voices_count: 0,
      error: null
    });
    mocks.stopChatStream.mockResolvedValue(true);
    mocks.clearAttachments.mockResolvedValue({ cleared_count: 0 });
    mocks.removeAttachment.mockResolvedValue({ removed: true });
    mocks.checkShortcutStatus.mockResolvedValue({
      platform: "linux",
      app_menu_path: "/tmp/app.desktop",
      app_menu_exists: false,
      desktop_path: null,
      desktop_exists: false
    });
  });

  it("isolates TelemetryHeader updates with zero re-renders of ChatComposer or MessageList", async () => {
    let headerRenders = 0;
    let listRenders = 0;
    let composerRenders = 0;

    render(
      <>
        <React.Profiler
          id="telemetry-header"
          onRender={() => {
            headerRenders += 1;
          }}
        >
          <TelemetryHeader />
        </React.Profiler>
        <React.Profiler
          id="message-list"
          onRender={() => {
            listRenders += 1;
          }}
        >
          <MessageList />
        </React.Profiler>
        <React.Profiler
          id="chat-composer"
          onRender={() => {
            composerRenders += 1;
          }}
        >
          <ChatComposer />
        </React.Profiler>
      </>
    );

    const listBaseline = listRenders;
    const composerBaseline = composerRenders;
    const headerBaseline = headerRenders;

    for (let tick = 1; tick <= 5; tick++) {
      mocks.getStatus.mockResolvedValueOnce(makeStatus(10 + tick, "live"));
      await act(async () => {
        await telemetryStore.refreshStatus();
      });
    }

    expect(headerRenders).toBeGreaterThan(headerBaseline);
    expect(screen.getByTestId("temu-borg-pill")).toHaveTextContent("15 ms");
    expect(listRenders).toBe(listBaseline);
    expect(composerRenders).toBe(composerBaseline);
  });

  it("switches all three themes, four UI scales, titlebar mode, and resets workspace layout with persistence", async () => {
    render(<App />);

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(await screen.findByTestId("settings-subtab-system"));

    fireEvent.click(screen.getByTestId("theme-btn-copper-slate"));
    expect(document.documentElement.dataset.theme).toBe("copper-slate");

    fireEvent.click(screen.getByTestId("theme-btn-high-contrast-mono"));
    expect(document.documentElement.dataset.theme).toBe("high-contrast-mono");

    fireEvent.click(screen.getByTestId("theme-btn-lavender-olive-copper"));
    expect(document.documentElement.dataset.theme).toBe("lavender-olive-copper");

    for (const scale of [90, 100, 115, 130] as const) {
      fireEvent.click(screen.getByTestId(`ui-scale-${scale}`));
      expect(document.documentElement.dataset.scale).toBe(String(scale));
    }

    expect(screen.getByTestId("custom-titlebar")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("toggle-custom-titlebar"));
    expect(screen.queryByTestId("custom-titlebar")).not.toBeInTheDocument();

    act(() => {
      layoutStore.setRailWidth(290);
      layoutStore.setInspectorWidth(430);
      layoutStore.setInspectorCollapsed(true);
    });
    expect(screen.queryByTestId("inspector-pane")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("settings-reset-layout-btn"));
    expect(layoutStore.getSnapshot().railWidth).toBe(DEFAULT_RAIL_WIDTH);
    expect(layoutStore.getSnapshot().inspectorWidth).toBe(DEFAULT_INSPECTOR_WIDTH);
    expect(screen.getByTestId("inspector-pane")).toBeInTheDocument();

    const savedRaw = window.localStorage.getItem(UI_PREFS_STORAGE_KEY);
    expect(savedRaw).toContain("lavender-olive-copper");
    expect(savedRaw).toContain("130");
  });

  it("supports Command Palette (Ctrl+K), fuzzy filtering, and keyboard actions", async () => {
    mocks.updateSafetyState.mockResolvedValue({
      read_only_mode: false,
      actions_enabled: false,
      kill_switch: false
    });

    render(<App />);
    await waitFor(() => expect(mocks.getStatus).toHaveBeenCalled());

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const paletteInput = await screen.findByTestId("command-palette-input");

    fireEvent.change(paletteInput, { target: { value: "Read-Only" } });
    fireEvent.keyDown(paletteInput, { key: "Enter" });

    await waitFor(() =>
      expect(mocks.updateSafetyState).toHaveBeenCalledWith({
        readOnlyMode: false,
        actionsEnabled: false
      })
    );
    expect(screen.queryByTestId("command-palette")).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(await screen.findByTestId("command-palette")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("command-palette-input"), { key: "Escape" });
    expect(screen.queryByTestId("command-palette")).not.toBeInTheDocument();
  });

  it("enforces approval rejection, expiry lock, and never auto-focuses Approve button", async () => {
    mocks.rejectAction.mockResolvedValue({ status: "rejected" });

    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /Approvals/ }));

    const approveLive = await screen.findByTestId("approve-action-apr_live_1");
    expect(document.activeElement).not.toBe(approveLive);

    const expiredCard = screen.getByTestId("action-approval-apr_exp_2");
    expect(expiredCard).toHaveTextContent("EXPIRED");
    expect(screen.queryByTestId("approve-action-apr_exp_2")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("reject-action-apr_live_1"));
    await waitFor(() => expect(mocks.rejectAction).toHaveBeenCalledWith("apr_live_1"));
  });

  it("supports keyboard navigation across views, inspector, and voice capture hotkey", async () => {
    mocks.voiceSttStart.mockResolvedValue({ recording: true });

    render(<App />);
    await waitFor(() => expect(screen.getByTestId("chat-workspace")).toBeInTheDocument());

    fireEvent.keyDown(window, { key: "m", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(mocks.voiceSttStart).toHaveBeenCalledTimes(1));

    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(screen.queryByTestId("inspector-pane")).not.toBeInTheDocument();
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(screen.getByTestId("inspector-pane")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "3", ctrlKey: true });
    expect(await screen.findByTestId("observability-view")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "4", ctrlKey: true });
    expect(await screen.findByTestId("settings-view")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "2", ctrlKey: true });
    expect(await screen.findByTestId("approval-queue")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "1", ctrlKey: true });
    expect(await screen.findByTestId("chat-workspace")).toBeInTheDocument();
  });

  it("shows honest UNAVAILABLE state and manual Retry actions when LM Studio and Temu Borg are offline", async () => {
    mocks.getStatus.mockResolvedValue(makeStatus(0, "unavailable"));

    render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId("lm-studio-unavailable-banner")).toHaveTextContent("UNAVAILABLE");
      expect(screen.getByTestId("temu-borg-pill")).toHaveTextContent("UNAVAILABLE");
    });

    const beforeStatusCalls = mocks.getStatus.mock.calls.length;
    fireEvent.click(screen.getByTestId("retry-adapter-temu-borg"));
    await waitFor(() => expect(mocks.getStatus.mock.calls.length).toBeGreaterThan(beforeStatusCalls));

    const beforeModelCalls = mocks.getModels.mock.calls.length;
    fireEvent.click(screen.getByTestId("retry-models-btn"));
    await waitFor(() => expect(mocks.getModels.mock.calls.length).toBeGreaterThan(beforeModelCalls));
  });

  it("renders syntax-highlighted Markdown code blocks with Copy and sticky Jump-to-Latest pill", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true
    });

    mocks.sendChatMessage.mockImplementation(async ({ requestId }: { requestId: string }) => {
      chatStore.handleChatEvent({
        request_id: requestId,
        type: "text_delta",
        text: "```python\ndef hello(): return 1\n```"
      });
      chatStore.handleChatEvent({
        request_id: requestId,
        type: "done"
      });
    });

    render(<App />);
    const input = screen.getByLabelText("Message input");
    fireEvent.change(input, { target: { value: "Show python snippet" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const copyBtn = await screen.findByRole("button", { name: "Copy code block" });
    const keywordSpan = document.querySelector(".hljs-keyword");
    expect(keywordSpan).not.toBeNull();
    expect(keywordSpan).toHaveTextContent("def");

    fireEvent.click(copyBtn);
    expect(writeText).toHaveBeenCalledWith("def hello(): return 1");

    const scroller = screen.getByTestId("chat-message-list");
    Object.defineProperty(scroller, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 300, configurable: true });
    Object.defineProperty(scroller, "scrollTop", { value: 100, writable: true, configurable: true });

    fireEvent.scroll(scroller);
    const jumpPill = await screen.findByTestId("jump-to-latest-btn");
    fireEvent.click(jumpPill);
    expect(scroller.scrollTop).toBe(1000);
    await waitFor(() => expect(screen.queryByTestId("jump-to-latest-btn")).not.toBeInTheDocument());
  });

  it("exposes Kayock Voice options menu from VoiceBar, Settings, and Command Palette with offline Retry", async () => {
    const offlineStatus = {
      service_id: "kayock-voice",
      status: "unreachable",
      mode: "openai_adapter",
      source: "http://127.0.0.1:8768/health",
      observed_at: "2026-12-06T01:40:00Z",
      latency_ms: 0,
      engines: { kokoro: false, piper: false, rvc: false },
      kokoro_voice_count: 0,
      profiles_count: 0,
      special_voices_count: 0,
      error: "Connection refused"
    };
    mocks.getKayockVoiceStatus
      .mockResolvedValueOnce(offlineStatus)
      .mockResolvedValueOnce(offlineStatus);
    mocks.updateSettings.mockResolvedValue({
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
        tts_engine: "kayock-voice",
        require_tts_preview: true,
        kayock_voice_enabled: true,
        kayock_voice_mode: "native",
        kayock_voice_base_url: "https://127.0.0.1:8766",
        kayock_voice_default_voice: "batman",
        kayock_voice_speed: 1.0,
        kayock_voice_volume: 1.0,
        kayock_voice_output_device: null,
        kayock_voice_auto_speak: false,
        kayock_voice_rvc_memory_safe: true,
        theme: "dark-high-contrast",
        font_scale: "normal",
        launch_on_startup: false
      },
      safety: { read_only_mode: true, actions_enabled: false, kill_switch: false },
      secrets: {
        gemini: { configured: true, source: "keyring", masked_hint: "...1234" },
        temu_borg: { configured: false, source: "none", masked_hint: null }
      },
      available_adapters: [
        "lm-studio",
        "temu-borg",
        "homelab",
        "calendar-tasks",
        "voice",
        "kayock-voice"
      ]
    });

    render(<App />);
    const gearBtn = await screen.findByTestId("voice-kayock-settings-btn");
    fireEvent.click(gearBtn);

    const kvMenu = await screen.findByTestId("kayock-voice-menu");
    expect(kvMenu).toBeInTheDocument();
    expect(await screen.findByTestId("kayock-unavailable-banner")).toHaveTextContent("Connection refused");

    fireEvent.click(screen.getByTestId("kayock-retry-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("kayock-status-pill")).toHaveTextContent("LIVE")
    );

    const voiceSelect = screen.getByTestId("kayock-voice-select");
    expect(voiceSelect).toHaveTextContent("Captain Picard");
    expect(voiceSelect).toHaveTextContent("Batman [RVC]");

    fireEvent.change(screen.getByTestId("kayock-mode-select"), { target: { value: "native" } });
    expect(screen.getByTestId("kayock-base-url-input")).toHaveValue("https://127.0.0.1:8766");
    fireEvent.change(voiceSelect, { target: { value: "batman" } });
    expect(screen.getByTestId("kayock-vram-warning")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("kayock-test-btn"));
    await waitFor(() =>
      expect(mocks.testKayockVoiceConnection).toHaveBeenCalledWith({
        mode: "native",
        baseUrl: "https://127.0.0.1:8766"
      })
    );

    fireEvent.click(screen.getByTestId("save-kayock-settings-btn"));
    await waitFor(() =>
      expect(mocks.updateSettings).toHaveBeenCalledWith(
        expect.objectContaining({
          kayock_voice_mode: "native",
          kayock_voice_default_voice: "batman",
          tts_engine: "kayock-voice"
        })
      )
    );

    // Command Palette jumps cleanly to Kayock Voice menu
    layoutStore.setActiveTab("chat");
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const palInput = await screen.findByTestId("command-palette-input");
    fireEvent.change(palInput, { target: { value: "Open Kayock Voice" } });
    fireEvent.keyDown(palInput, { key: "Enter" });
    expect(await screen.findByTestId("kayock-voice-menu")).toBeInTheDocument();
  });

  it("supports hard-stopping an active chat stream and ignores stale trailing chunks", async () => {
    let resolvePendingSend: (() => void) | null = null;
    let capturedRequestId = "";
    mocks.sendChatMessage.mockImplementation(
      (params: { requestId: string }) =>
        new Promise<void>((resolve) => {
          capturedRequestId = params.requestId;
          resolvePendingSend = resolve;
        })
    );

    render(<App />);
    const input = await screen.findByLabelText("Message input");
    fireEvent.change(input, { target: { value: "Long running request" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const stopBtn = await screen.findByTestId("stop-chat-btn");
    expect(stopBtn).toBeInTheDocument();
    expect(capturedRequestId).toBeTruthy();

    act(() => {
      chatStore.handleChatEvent({
        request_id: capturedRequestId,
        type: "text_delta",
        text: "Partial reply"
      });
    });

    fireEvent.click(stopBtn);
    await waitFor(() =>
      expect(mocks.stopChatStream).toHaveBeenCalledWith(capturedRequestId)
    );
    expect(screen.queryByTestId("stop-chat-btn")).not.toBeInTheDocument();
    expect(screen.getByTestId("message-stopped-badge")).toHaveTextContent("stopped");

    // Late chunks for the stopped request must be ignored; resolving send must not error
    act(() => {
      chatStore.handleChatEvent({
        request_id: capturedRequestId,
        type: "text_delta",
        text: " STALE_AFTER_STOP"
      });
      resolvePendingSend?.();
    });
    expect(screen.getByText("Partial reply")).toBeInTheDocument();
    expect(screen.queryByText(/STALE_AFTER_STOP/)).not.toBeInTheDocument();
  });

  it("supports picking, pasting, previewing, removing, and sending attachments with warnings", async () => {
    mocks.pickAndStageAttachments.mockResolvedValueOnce([
      {
        id: "att_code_1",
        filename: "app.py",
        size_bytes: 42,
        sha256: "abcdef1234567890",
        mime_type: "text/x-python",
        category: "text",
        status: "ready",
        truncated: false,
        estimated_tokens: 11,
        warning: null,
        error: null,
        thumbnail_data_url: null
      }
    ]);
    mocks.getAttachmentPreview.mockResolvedValueOnce({
      id: "att_code_1",
      filename: "app.py",
      size_bytes: 42,
      sha256: "abcdef1234567890",
      mime_type: "text/x-python",
      category: "text",
      status: "ready",
      truncated: false,
      estimated_tokens: 11,
      text_preview: "print('hello attachment')",
      image_data_url: null
    });
    mocks.stagePastedAttachment.mockResolvedValueOnce({
      id: "att_img_2",
      filename: "clipboard.png",
      size_bytes: 120,
      sha256: "9999888877776666",
      mime_type: "image/png",
      category: "image",
      status: "ready",
      truncated: false,
      estimated_tokens: 258,
      thumbnail_data_url: "data:image/png;base64,AA=="
    });
    let capturedRequestId = "";
    mocks.sendChatMessage.mockImplementationOnce(
      async (params: { requestId: string; attachmentIds?: string[] }) => {
        capturedRequestId = params.requestId;
      }
    );

    render(<App />);
    const attachBtn = await screen.findByTestId("attach-files-btn");
    fireEvent.click(attachBtn);

    const codeChip = await screen.findByTestId("attachment-chip-att_code_1");
    expect(codeChip).toHaveTextContent("app.py");

    // Click chip -> opens preview modal
    fireEvent.click(codeChip.querySelector(".attachment-chip-main") as HTMLElement);
    const modal = await screen.findByTestId("attachment-preview-modal");
    expect(modal).toBeInTheDocument();
    expect(await screen.findByTestId("attachment-preview-text")).toHaveTextContent(
      "print('hello attachment')"
    );
    fireEvent.click(screen.getByTestId("close-attachment-preview-btn"));
    expect(screen.queryByTestId("attachment-preview-modal")).not.toBeInTheDocument();

    // Paste image -> creates image chip
    const pastedBytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47]);
    const pastedFile = new File([pastedBytes], "clipboard.png", { type: "image/png" });
    Object.defineProperty(pastedFile, "arrayBuffer", {
      value: async () => pastedBytes.buffer
    });
    const input = screen.getByLabelText("Message input");
    fireEvent.paste(input, { clipboardData: { files: [pastedFile] } });
    expect(await screen.findByTestId("attachment-chip-att_img_2")).toHaveTextContent("clipboard.png");

    // Remove first chip -> only image chip remains
    fireEvent.click(screen.getByTestId("remove-attachment-att_code_1"));
    expect(mocks.removeAttachment).toHaveBeenCalledWith("att_code_1");
    expect(screen.queryByTestId("attachment-chip-att_code_1")).not.toBeInTheDocument();

    // Send with empty draft (attachment only)
    const sendBtn = screen.getByRole("button", { name: "Send" });
    expect(sendBtn).not.toBeDisabled();
    fireEvent.click(sendBtn);

    await waitFor(() =>
      expect(mocks.sendChatMessage).toHaveBeenCalledWith(
        expect.objectContaining({
          attachmentIds: ["att_img_2"]
        })
      )
    );
    expect(screen.queryByTestId("attachment-chip-strip")).not.toBeInTheDocument();
    expect(screen.getByTestId("message-attachments")).toHaveTextContent("clipboard.png");

    act(() => {
      chatStore.handleChatEvent({
        request_id: capturedRequestId,
        type: "warning",
        warning: "Active LM Studio model does not report vision support."
      });
    });
    expect(screen.getByTestId("message-warning-banner")).toHaveTextContent(
      "does not report vision support"
    );
  });
});
