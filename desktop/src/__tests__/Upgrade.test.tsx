import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { ChatComposer } from "../components/ChatComposer";
import { MessageList } from "../components/MessageList";
import { QuickSummonBar } from "../components/QuickSummonBar";
import { TelemetryHeader } from "../components/TelemetryHeader";
import { alertStore } from "../stores/alertStore";
import { approvalStore } from "../stores/approvalStore";
import { chatStore } from "../stores/chatStore";
import { kayockVoiceStore } from "../stores/kayockVoiceStore";
import { layoutStore } from "../stores/layoutStore";
import { settingsStore } from "../stores/settingsStore";
import { telemetryStore } from "../stores/telemetryStore";
import { threadStore } from "../stores/threadStore";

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

describe("Full Upgrade Feature Suite", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    layoutStore.reset();
    telemetryStore.reset();
    chatStore.reset();
    approvalStore.reset();
    settingsStore.reset();
    kayockVoiceStore.reset();
    threadStore.reset();
    alertStore.reset();

    mocks.getSafetyState.mockResolvedValue({
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false
    });
    mocks.getStatus.mockResolvedValue({
      version: "0.2.0",
      mode: "live",
      read_only_mode: true,
      actions_enabled: false,
      kill_switch_active: false,
      observed_at: "2026-12-06T09:00:00Z",
      adapters: [],
      tool_permissions: [],
      audit_events: [],
      pending_memory_count: 0,
      pending_action_count: 0
    });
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
      lm_studio: { status: "healthy", error: null, loaded_models: [], available_models: [] }
    });
    mocks.getMemoryProposals.mockResolvedValue({ count: 0, proposals: [] });
    mocks.getActionApprovals.mockResolvedValue({ count: 0, approvals: [] });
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
        launch_on_startup: false,
        minimize_to_tray: false,
        quick_summon_hotkey: "Alt+Space"
      },
      safety: { read_only_mode: true, actions_enabled: false, kill_switch: false },
      secrets: {
        gemini: { configured: true, source: "keyring" },
        temu_borg: { configured: false, source: "none" }
      },
      available_adapters: ["lm-studio", "temu-borg", "homelab", "calendar-tasks", "voice"]
    });
    mocks.getApiKeyStatus.mockResolvedValue({ configured: false, source: "none" });
    mocks.getHomelabAllowlist.mockResolvedValue({
      path: "/tmp/allow.json",
      services: {},
      nodes: {},
      maintenance_scripts_count: 0
    });
    mocks.getVoiceDevices.mockResolvedValue({ devices: [], selected: null });
    mocks.getKayockVoiceStatus.mockResolvedValue({
      service_id: "kayock-voice",
      status: "healthy",
      mode: "openai_adapter",
      source: "http://127.0.0.1:8768/health",
      observed_at: "2026-12-06T09:00:00Z",
      latency_ms: 4.0,
      engines: { kokoro: true, piper: true, rvc: false },
      kokoro_voice_count: 1,
      profiles_count: 0,
      special_voices_count: 0,
      error: null
    });
    mocks.listKayockVoices.mockResolvedValue({
      service_id: "kayock-voice",
      status: "healthy",
      mode: "openai_adapter",
      source: "http://127.0.0.1:8768/v1/voices",
      observed_at: "2026-12-06T09:00:00Z",
      latency_ms: 4.0,
      voices: [],
      categories: { piper: [], special_rvc: [], profiles: [], kokoro: [] },
      total_count: 0,
      truncated: false,
      error: null
    });
    mocks.checkShortcutStatus.mockResolvedValue({
      platform: "linux",
      app_menu_path: "/tmp/tim.desktop",
      app_menu_exists: false,
      desktop_exists: false
    });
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
    mocks.listThreads.mockResolvedValue({
      threads: [
        {
          thread_id: "thr_alpha",
          title: "GPU Thermal Check",
          pinned: true,
          provider: "gemini",
          model: "gemini-4-hydrogen",
          created_at: "2026-12-06T08:00:00Z",
          updated_at: "2026-12-06T08:05:00Z",
          last_message_preview: "RTX 3050 at 45C",
          message_count: 2
        }
      ],
      count: 1,
      query: ""
    });
    mocks.getThread.mockResolvedValue({
      thread_id: "thr_alpha",
      title: "GPU Thermal Check",
      pinned: true,
      provider: "gemini",
      model: "gemini-4-hydrogen",
      created_at: "2026-12-06T08:00:00Z",
      updated_at: "2026-12-06T08:05:00Z",
      last_message_preview: "RTX 3050 at 45C",
      message_count: 2,
      messages: [
        { id: "m1", role: "user", content: "Check GPU temp", tools: [] },
        { id: "m2", role: "assistant", content: "RTX 3050 at 45C", tools: [] }
      ]
    });
    mocks.createThread.mockResolvedValue({
      thread_id: "thr_new",
      title: "New Chat",
      pinned: false,
      provider: "gemini",
      model: "gemini-4-hydrogen",
      created_at: "2026-12-06T09:00:00Z",
      updated_at: "2026-12-06T09:00:00Z",
      last_message_preview: "",
      message_count: 0
    });
    mocks.checkAlerts.mockResolvedValue({
      observed_at: "2026-12-06T09:00:00Z",
      read_only: true,
      alerts_enabled: true,
      quiet_hours_active: false,
      active_alerts: [],
      triggered: [],
      briefing_due: false,
      briefing_date: null
    });
  });

  it("supports searchable persistent Threads sidebar (create, search, pin, load)", async () => {
    mocks.updateThread.mockResolvedValue({});

    render(<App />);
    const threadBtn = await screen.findByTestId("thread-select-thr_alpha");
    fireEvent.click(threadBtn);

    await waitFor(() => expect(mocks.getThread).toHaveBeenCalledWith("thr_alpha"));
    await waitFor(() =>
      expect(screen.getByTestId("chat-message-list")).toHaveTextContent("RTX 3050 at 45C")
    );

    fireEvent.change(screen.getByTestId("threads-search-input"), {
      target: { value: "GPU" }
    });
    await waitFor(() =>
      expect(mocks.listThreads).toHaveBeenCalledWith({ query: "GPU", limit: 100 })
    );

    fireEvent.click(screen.getByTestId("thread-pin-thr_alpha"));
    await waitFor(() =>
      expect(mocks.updateThread).toHaveBeenCalledWith({
        threadId: "thr_alpha",
        pinned: false
      })
    );

    fireEvent.click(screen.getByTestId("threads-new-btn"));
    await waitFor(() => expect(mocks.createThread).toHaveBeenCalled());
  });

  it("renders CalendarTasksView, HomelabView, MemoryView with approval-gated actions and Daily Briefing consent gate", async () => {
    mocks.getCalendarOverview.mockResolvedValue({
      status: "healthy",
      observed_at: "2026-12-06T09:00:00Z",
      events: [
        {
          event_id: "evt_1",
          title: "Standup Sync",
          start_at: "2026-12-06T10:00:00Z",
          end_at: "2026-12-06T10:30:00Z",
          location: "Desk"
        }
      ],
      tasks: [
        {
          task_id: "tsk_1",
          title: "Verify backups",
          status: "open",
          priority: "high",
          due_at: "2026-12-06T17:00:00Z"
        }
      ],
      counts: { open_tasks: 1, completed_tasks: 0, local_events: 1, synced_events: 0 },
      error: null
    });
    mocks.previewAction.mockResolvedValue({ approval_id: "apr_cal_1", status: "pending" });
    mocks.getDailyBriefing.mockResolvedValue({
      date: "2026-12-06",
      observed_at: "2026-12-06T09:00:00Z",
      read_only: true,
      calendar: {
        status: "healthy",
        events: [],
        due_today_tasks: [],
        overdue_tasks: [],
        high_priority_tasks: [],
        summary: { event_count: 1, due_today_count: 1, overdue_count: 0, open_task_count: 1 }
      },
      homelab: { status: "healthy", source: "local", observed_at: "2026-12-06T09:00:00Z", latency_ms: 1 },
      temu_borg: { status: "healthy" },
      summary: {
        event_count: 1,
        due_today_count: 1,
        overdue_count: 0,
        open_task_count: 1,
        homelab_status: "healthy",
        temu_borg_status: "healthy"
      },
      speech_text: "Daily briefing for 2026-12-06. 1 calendar event today."
    });
    mocks.voiceTtsPreview.mockResolvedValue({
      preview_id: "prev_brief_1",
      text: "Daily briefing for 2026-12-06. 1 calendar event today.",
      char_count: 52,
      engine: "kayock-voice",
      status: "preview_ready",
      playback_allowed: false,
      consent_required: true
    });
    mocks.voiceTtsPlay.mockResolvedValue({ played: true, status: "played" });
    mocks.getHomelabOverview.mockResolvedValue({
      observed_at: "2026-12-06T09:00:00Z",
      read_only: true,
      homelab: {
        status: "healthy",
        metrics: {
          status: "healthy",
          source: "local:psutil",
          observed_at: "2026-12-06T09:00:00Z",
          latency_ms: 2.1,
          cpu: { percent: 18.4, logical_cores: 16 },
          memory: { total_bytes: 32 * 1024 ** 3, used_bytes: 8 * 1024 ** 3, available_bytes: 24 * 1024 ** 3, percent: 25 },
          disk: { mount: "/", total_bytes: 500 * 1024 ** 3, used_bytes: 200 * 1024 ** 3, free_bytes: 300 * 1024 ** 3, percent: 40 },
          gpus: [{ name: "RTX 3050", utilization_percent: 12, memory_used_mib: 1024, memory_total_mib: 6144, temperature_c: 44 }],
          temperatures: [{ sensor: "k10temp:Tctl", current_c: 49.5 }]
        },
        services: [{ service_name: "kayock", kind: "systemd", status: "healthy", latency_ms: 4.1, allow_restart: true }],
        nodes: [{ node_id: "borg-node", kind: "http_health", status: "healthy", latency_ms: 2.0 }],
        maintenance_scripts: []
      },
      temu_borg: {
        status: "healthy",
        health: { status: "healthy", source: "http://127.0.0.1:8080/health", latency_ms: 3.1, loaded_models: ["qwen3.5-9b"], mcp_tool_count: 4 },
        identity: null
      }
    });
    mocks.getMemoryRecords.mockResolvedValue({
      namespaces: ["lab"],
      count: 1,
      records: [
        {
          id: "mem_1",
          namespace: "lab",
          key: "gpu",
          value: "RTX 3050",
          source: "operator",
          version: 1,
          created_at: "2026-12-06T08:00:00Z",
          updated_at: "2026-12-06T08:00:00Z"
        }
      ]
    });
    mocks.proposeMemory.mockResolvedValue({ proposal_id: "prop_mem_1", status: "pending" });

    render(<App />);

    // Calendar & Daily Briefing
    fireEvent.click(screen.getByTestId("nav-calendar"));
    expect(await screen.findByText("Standup Sync")).toBeInTheDocument();
    expect(screen.getByText("Verify backups")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("complete-task-tsk_1"));
    await waitFor(() =>
      expect(mocks.previewAction).toHaveBeenCalledWith(
        expect.objectContaining({ action_name: "calendar_task_complete" })
      )
    );

    fireEvent.click(screen.getByTestId("briefing-refresh-btn"));
    expect(await screen.findByTestId("briefing-speech-summary")).toHaveTextContent(
      "Daily briefing for 2026-12-06"
    );

    fireEvent.click(screen.getByTestId("briefing-read-aloud-btn"));
    expect(await screen.findByTestId("briefing-tts-preview")).toBeInTheDocument();
    expect(mocks.voiceTtsPlay).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("briefing-tts-confirm-btn"));
    await waitFor(() => expect(mocks.voiceTtsPlay).toHaveBeenCalledWith("prev_brief_1", true));

    // Homelab view
    fireEvent.click(screen.getByTestId("nav-homelab"));
    expect(await screen.findByText("RTX 3050")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("restart-service-kayock"));
    await waitFor(() =>
      expect(mocks.previewAction).toHaveBeenCalledWith(
        expect.objectContaining({
          action_name: "homelab_restart_service",
          args: { service_name: "kayock" }
        })
      )
    );

    // Memory view
    fireEvent.click(screen.getByTestId("nav-memory"));
    expect(await screen.findByTestId("memory-row-mem_1")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("memory-edit-mem_1"));
    fireEvent.change(screen.getByTestId("memory-proposal-value-input"), {
      target: { value: "2x RTX 3050" }
    });
    fireEvent.click(screen.getByTestId("memory-submit-proposal-btn"));
    await waitFor(() =>
      expect(mocks.proposeMemory).toHaveBeenCalledWith(
        expect.objectContaining({
          operation: "update",
          record_id: "mem_1",
          value: "2x RTX 3050"
        })
      )
    );
  });

  it("renders QuickSummonBar with STT push-to-talk and Expand to Full Window", async () => {
    mocks.voiceSttStart.mockResolvedValue({ recording: true });
    mocks.voiceSttStop.mockResolvedValue({ status: "ok", text: "Summarize alerts" });
    mocks.expandQuickSummonToMain.mockResolvedValue(undefined);

    render(<QuickSummonBar />);
    fireEvent.click(screen.getByTestId("quick-summon-ptt-btn"));
    await waitFor(() => expect(mocks.voiceSttStart).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId("quick-summon-ptt-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("quick-summon-input")).toHaveValue("Summarize alerts")
    );

    fireEvent.click(screen.getByTestId("quick-summon-expand-btn"));
    await waitFor(() =>
      expect(mocks.expandQuickSummonToMain).toHaveBeenCalledWith({
        sessionId: null,
        draftText: "Summarize alerts"
      })
    );
  });

  it("isolates alertStore and telemetryStore updates with zero ChatComposer or MessageList re-renders", async () => {
    let listRenders = 0;
    let composerRenders = 0;

    render(
      <>
        <TelemetryHeader />
        <React.Profiler
          id="msg-list"
          onRender={() => {
            listRenders += 1;
          }}
        >
          <MessageList />
        </React.Profiler>
        <React.Profiler
          id="composer"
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

    mocks.checkAlerts.mockResolvedValue({
      observed_at: "2026-12-06T09:01:00Z",
      read_only: true,
      alerts_enabled: true,
      quiet_hours_active: false,
      active_alerts: [
        { key: "k1", category: "homelab", severity: "warning", title: "Temp", body: "86C" }
      ],
      triggered: [],
      briefing_due: false,
      briefing_date: null
    });

    await act(async () => {
      await telemetryStore.refreshStatus();
      await alertStore.checkNow(false);
    });

    expect(listRenders).toBe(listBaseline);
    expect(composerRenders).toBe(composerBaseline);
  });
});
