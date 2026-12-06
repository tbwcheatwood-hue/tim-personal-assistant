import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ChatComposer } from "../components/ChatComposer";
import { MessageList } from "../components/MessageList";
import { ObservabilityView } from "../components/ObservabilityView";
import { SettingsView } from "../components/SettingsView";
import { ToolCallCard } from "../components/ToolCallCard";
import { TelemetryHeader } from "../components/TelemetryHeader";
import { VaultView } from "../components/VaultView";
import { chatStore } from "../stores/chatStore";
import { layoutStore } from "../stores/layoutStore";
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
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  getApiKeyStatus: vi.fn(),
  setApiKey: vi.fn(),
  clearApiKey: vi.fn(),
  testGeminiConnection: vi.fn(),
  getHomelabAllowlist: vi.fn(),
  saveHomelabAllowlist: vi.fn(),
  getVoiceDevices: vi.fn(),
  getVoiceStatus: vi.fn(),
  mcpHubListServers: vi.fn(),
  mcpHubUpsertServer: vi.fn(),
  mcpHubDeleteServer: vi.fn(),
  mcpHubRefreshServer: vi.fn(),
  mcpHubSetToolPolicy: vi.fn(),
  mcpHubListTasks: vi.fn(),
  mcpHubGetTask: vi.fn(),
  mcpHubUpdateTask: vi.fn(),
  mcpHubCancelTask: vi.fn(),
  mcpHubListElicitations: vi.fn(),
  mcpHubRespondElicitation: vi.fn(),
  pickVaultFolder: vi.fn(),
  vaultListFolders: vi.fn(),
  vaultAddFolder: vi.fn(),
  vaultRemoveFolder: vi.fn(),
  vaultIndex: vi.fn(),
  vaultStatus: vi.fn(),
  vaultSearch: vi.fn(),
  getUsageTelemetry: vi.fn(),
  captureScreenRegion: vi.fn(),
  captureClipboardContext: vi.fn(),
  getSnapHotkeyStatus: vi.fn(),
  updateSnapHotkey: vi.fn(),
  getEmailTriage: vi.fn(),
  testEmailConnection: vi.fn(),
  pickSnapshotSavePath: vi.fn(),
  pickSnapshotOpenPath: vi.fn(),
  exportEncryptedSnapshot: vi.fn(),
  restoreEncryptedSnapshot: vi.fn(),
  getPeerSyncStatus: vi.fn(),
  peerSyncPush: vi.fn(),
  peerSyncPull: vi.fn(),
  listThreads: vi.fn()
}));

vi.mock("../api", () => ({
  bridgeApi: {
    ...mocks,
    onChatEvent: async () => () => {},
    onLifecycleEvent: async () => () => {},
    onTrayStateChanged: async () => () => {},
    onQuickSummonExpand: async () => () => {},
    onQuickSummonFocus: async () => () => {},
    onSnapToChat: async () => () => {}
  }
}));

describe("6-Phase Expansion Features", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    layoutStore.reset();
    chatStore.reset();
    telemetryStore.reset();
    settingsStore.reset();

    mocks.vaultListFolders.mockResolvedValue({
      folders: [
        {
          folder_id: "vf_1",
          path: "/home/tim/notes",
          namespace: "homelab",
          enabled: true,
          created_at: "2026-12-06T00:00:00Z",
          file_count: 4,
          chunk_count: 12
        }
      ],
      status: {
        running: false,
        folder_id: null,
        processed_files: 4,
        total_files: 4,
        skipped_unchanged: 0,
        indexed_chunks: 12,
        embeddings_status: "offline_fts_only",
        last_error: "LM Studio offline",
        last_completed_at: "2026-12-06T00:00:05Z",
        folder_count: 1,
        file_count: 4,
        chunk_count: 12,
        embedded_chunk_count: 0,
        namespaces: ["homelab"]
      }
    });
    mocks.vaultIndex.mockResolvedValue({
      status: {
        running: false,
        folder_id: null,
        processed_files: 4,
        total_files: 4,
        skipped_unchanged: 0,
        indexed_chunks: 12,
        embeddings_status: "offline_fts_only",
        last_error: "LM Studio offline",
        last_completed_at: "2026-12-06T00:00:05Z",
        folder_count: 1,
        file_count: 4,
        chunk_count: 12,
        embedded_chunk_count: 0,
        namespaces: ["homelab"]
      }
    });
    mocks.vaultSearch.mockResolvedValue({
      query: "gpu thermals",
      namespace: "homelab",
      retrieval_mode: "fts5_only",
      embeddings_online: false,
      embeddings_note: "Local embeddings offline; degraded to FTS5 lexical retrieval",
      results: [
        {
          chunk_id: "vc_1",
          namespace: "homelab",
          file_path: "/home/tim/notes/gpu.md",
          start_line: 1,
          end_line: 3,
          page_number: null,
          excerpt: "RTX GPU thermals stay under 72C.",
          score: 0.912,
          untrusted_data: true
        }
      ],
      untrusted_data: true
    });
    mocks.mcpHubListServers.mockResolvedValue({
      servers: [
        {
          server_id: "notes",
          name: "Notes MCP",
          transport: "stdio",
          enabled: true,
          status: "live",
          default_mode: "approval_gated",
          timeout_seconds: 30,
          max_response_bytes: 65536,
          token_configured: false,
          tasks_supported: true,
          elicitation_supported: true,
          tools: [
            {
              server_id: "notes",
              name: "search_notes",
              description: "Search notes",
              input_schema: { type: "object", properties: {} },
              enabled: true,
              effective_mode: "read_only"
            }
          ]
        }
      ]
    });
    mocks.mcpHubListTasks.mockResolvedValue({ tasks: [] });
    mocks.mcpHubListElicitations.mockResolvedValue({
      elicitations: [
        {
          elicitation_id: "elicit_url_1",
          server_id: "notes",
          mode: "url",
          message: "Open device authorization page",
          url: "https://example.com/oauth",
          status: "pending",
          created_at: "2026-12-06T00:00:00Z",
          url_consent_granted: false
        }
      ]
    });
    mocks.mcpHubRespondElicitation.mockResolvedValue({
      elicitation: {
        elicitation_id: "elicit_url_1",
        server_id: "notes",
        mode: "url",
        message: "Open device authorization page",
        url: "https://example.com/oauth",
        status: "accepted",
        created_at: "2026-12-06T00:00:00Z",
        url_consent_granted: true
      }
    });
    mocks.getUsageTelemetry.mockResolvedValue({
      window_days: 30,
      total_turns: 4,
      total_prompt_tokens: 1200,
      total_completion_tokens: 600,
      total_tokens: 1800,
      avg_tokens_per_sec: 48.5,
      avg_first_token_latency_ms: 145.2,
      estimated_gemini_spend_usd: 0.0012,
      by_provider: [
        {
          provider: "temu-borg",
          turns: 3,
          prompt_tokens: 600,
          completion_tokens: 300,
          total_tokens: 900,
          avg_tokens_per_sec: 52.0,
          avg_first_token_latency_ms: 110.0,
          estimated_cost_usd: 0.0
        },
        {
          provider: "gemini",
          turns: 1,
          prompt_tokens: 600,
          completion_tokens: 300,
          total_tokens: 900,
          avg_tokens_per_sec: 38.0,
          avg_first_token_latency_ms: 250.0,
          estimated_cost_usd: 0.0012
        }
      ],
      latency_trend: [
        {
          turn_id: "t1",
          created_at: "2026-12-06T00:00:00Z",
          provider: "temu-borg",
          model: "local-7b",
          routing_mode: "auto_smart",
          routing_reason: "auto_smart_short_local",
          prompt_tokens: 200,
          completion_tokens: 100,
          total_tokens: 300,
          tokens_per_sec: 50,
          first_token_latency_ms: 110,
          total_latency_ms: 500,
          estimated_cost_usd: 0,
          status: "ok"
        }
      ]
    });
  });

  it("renders Knowledge Vault with honest FTS5-only status, indexing, and cited search", async () => {
    render(<VaultView />);

    await waitFor(() => {
      expect(screen.getByTestId("vault-embeddings-badge")).toHaveTextContent(
        "FTS5-ONLY (EMBEDDINGS OFFLINE)"
      );
    });

    fireEvent.change(screen.getByLabelText("Search Knowledge Vault"), {
      target: { value: "gpu thermals" }
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(screen.getByText(/\/home\/tim\/notes\/gpu\.md:L1-L3/)).toBeInTheDocument();
      expect(screen.getByText(/RTX GPU thermals stay under 72C/)).toBeInTheDocument();
    });
  });

  it("enforces URL elicitation consent in McpHubTab and renders MCP Task progress in ToolCallCard", async () => {
    mocks.mcpHubGetTask.mockResolvedValue({
      task: {
        task_id: "task_123",
        server_id: "notes",
        tool_name: "long_job",
        status: "completed",
        status_message: "Finished scan",
        created_at: "2026-12-06T00:00:00Z",
        last_updated_at: "2026-12-06T00:00:05Z"
      }
    });

    render(
      <ToolCallCard
        tool={{
          call_id: "tc_mcp_1",
          name: "mcp_call_tool",
          adapter: "mcp-hub",
          mcp_server_id: "notes",
          arguments: { server_id: "notes", tool_name: "long_job" },
          untrusted_data: true,
          mcp_task: {
            task_id: "task_123",
            server_id: "notes",
            tool_name: "long_job",
            status: "working",
            status_message: "Scanning...",
            created_at: "2026-12-06T00:00:00Z",
            last_updated_at: "2026-12-06T00:00:01Z"
          }
        }}
      />
    );
    expect(screen.getByText("TASK: WORKING")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Poll Task" }));
    await waitFor(() => {
      expect(screen.getByText("TASK: COMPLETED")).toBeInTheDocument();
    });

    layoutStore.setSettingsSection("mcp-hub");
    render(
      <SettingsView
        settingsData={null}
        safety={{ read_only_mode: true, actions_enabled: false, kill_switch: false }}
        geminiKeyStatus={null}
        temuKeyStatus={null}
        allowlist={null}
        voiceDevices={[]}
        shortcutStatus={null}
        onSaveSettings={async () => {}}
        onSaveApiKey={async () => {}}
        onClearApiKey={async () => {}}
        onTestGeminiKey={async () => ({ ok: true, status: "healthy", latency_ms: 10, error: null })}
        onSaveAllowlist={async () => {}}
        onRefreshVoiceDevices={async () => {}}
        onToggleSafety={async () => {}}
        onCheckShortcut={async () => ({
          platform: "linux",
          app_menu_path: "",
          app_menu_exists: false,
          desktop_exists: false
        })}
        onCreateShortcut={async () => ({
          created: false,
          needs_confirmation: false,
          existing_paths: [],
          written_paths: [],
          message: ""
        })}
        onSetLaunchOnStartup={async () => {}}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId("elicit-elicit_url_1")).toBeInTheDocument();
    });

    const acceptBtn = screen.getByRole("button", { name: "Accept" });
    expect(acceptBtn).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /I verified requesting server notes/i }));
    expect(acceptBtn).toBeEnabled();
    fireEvent.click(acceptBtn);
    await waitFor(() => {
      expect(mocks.mcpHubRespondElicitation).toHaveBeenCalledWith(
        expect.objectContaining({
          elicitationId: "elicit_url_1",
          action: "accept",
          urlConsentGranted: true
        })
      );
    });
  });

  it("renders UsageTelemetryPanel in ObservabilityView and Settings Routing/Email/Backup panels cleanly", async () => {
    mocks.getStatus.mockResolvedValue({
      mode: "live",
      observed_at: new Date().toISOString(),
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false,
      adapters: [],
      tool_permissions: [],
      pending_approvals: 0,
      pending_actions: 0,
      audit_events: []
    });
    mocks.getSafetyState.mockResolvedValue({
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false
    });
    await act(async () => {
      await telemetryStore.refreshStatus();
    });

    render(<ObservabilityView />);
    await waitFor(() => {
      expect(screen.getByTestId("usage-telemetry-panel")).toBeInTheDocument();
      expect(screen.getAllByText("$0.0012").length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText("48.5 tok/s")).toBeInTheDocument();
    });

    const mockSettingsData = {
      settings: {
        default_provider: "gemini" as const,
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
        tts_engine: "auto" as const,
        require_tts_preview: true,
        theme: "dark-high-contrast" as const,
        font_scale: "normal" as const,
        launch_on_startup: false,
        routing_mode: "auto_smart" as const,
        email_triage_enabled: false,
        peer_sync_enabled: false
      },
      safety: { read_only_mode: false, actions_enabled: true, kill_switch: false },
      secrets: {
        gemini: { name: "gemini_api_key", configured: true, source: "keyring", masked_hint: "...1234" },
        temu_borg: { name: "temu_borg_api_key", configured: false, source: "none", masked_hint: null }
      },
      available_adapters: ["lm-studio", "temu-borg", "email-triage"]
    };

    const saveSettingsSpy = vi.fn().mockResolvedValue(undefined);
    mocks.exportEncryptedSnapshot.mockResolvedValue({
      output_path: "/tmp/bak.timsnap",
      bridge_version: "0.2.0",
      created_at: "2026-12-06T00:00:00Z",
      secrets_excluded: true,
      file_count: 5,
      archive_bytes: 4096,
      archive_sha256: "abc"
    });

    layoutStore.setSettingsSection("api");
    const { rerender } = render(
      <SettingsView
        settingsData={mockSettingsData}
        safety={mockSettingsData.safety}
        geminiKeyStatus={mockSettingsData.secrets.gemini}
        temuKeyStatus={mockSettingsData.secrets.temu_borg}
        allowlist={null}
        voiceDevices={[]}
        shortcutStatus={null}
        onSaveSettings={saveSettingsSpy}
        onSaveApiKey={async () => {}}
        onClearApiKey={async () => {}}
        onTestGeminiKey={async () => ({ ok: true, status: "healthy", latency_ms: 5, error: null })}
        onSaveAllowlist={async () => {}}
        onRefreshVoiceDevices={async () => {}}
        onToggleSafety={async () => {}}
        onCheckShortcut={async () => ({
          platform: "linux",
          app_menu_path: "",
          app_menu_exists: false,
          desktop_exists: false
        })}
        onCreateShortcut={async () => ({
          created: false,
          needs_confirmation: false,
          existing_paths: [],
          written_paths: [],
          message: ""
        })}
        onSetLaunchOnStartup={async () => {}}
      />
    );
    expect(screen.getByTestId("setting-routing-mode")).toHaveValue("auto_smart");

    layoutStore.setSettingsSection("system");
    rerender(
      <SettingsView
        settingsData={mockSettingsData}
        safety={mockSettingsData.safety}
        geminiKeyStatus={mockSettingsData.secrets.gemini}
        temuKeyStatus={mockSettingsData.secrets.temu_borg}
        allowlist={null}
        voiceDevices={[]}
        shortcutStatus={null}
        onSaveSettings={saveSettingsSpy}
        onSaveApiKey={async () => {}}
        onClearApiKey={async () => {}}
        onTestGeminiKey={async () => ({ ok: true, status: "healthy", latency_ms: 5, error: null })}
        onSaveAllowlist={async () => {}}
        onRefreshVoiceDevices={async () => {}}
        onToggleSafety={async () => {}}
        onCheckShortcut={async () => ({
          platform: "linux",
          app_menu_path: "",
          app_menu_exists: false,
          desktop_exists: false
        })}
        onCreateShortcut={async () => ({
          created: false,
          needs_confirmation: false,
          existing_paths: [],
          written_paths: [],
          message: ""
        })}
        onSetLaunchOnStartup={async () => {}}
      />
    );

    fireEvent.change(screen.getByTestId("snapshot-path-input"), {
      target: { value: "/tmp/bak.timsnap" }
    });
    fireEvent.change(screen.getByTestId("snapshot-passphrase-input"), {
      target: { value: "super-strong-passphrase" }
    });
    fireEvent.click(screen.getByTestId("export-snapshot-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("snapshot-status-msg")).toHaveTextContent("secrets_excluded=true");
    });
    expect(screen.getByTestId("snapshot-passphrase-input")).toHaveValue("");
  });

  it("triggers user-initiated capture without polling re-renders on ChatComposer/MessageList", async () => {
    mocks.captureScreenRegion.mockResolvedValue({
      id: "att_screen",
      filename: "screen_region.png",
      size_bytes: 2048,
      sha256: "deadbeef",
      mime_type: "image/png",
      category: "image",
      status: "ready",
      truncated: false,
      estimated_tokens: 0
    });

    let composerRenders = 0;
    let messageListRenders = 0;
    const TrackedComposer = () => {
      composerRenders += 1;
      return <ChatComposer />;
    };
    const TrackedMessages = () => {
      messageListRenders += 1;
      return <MessageList />;
    };

    render(
      <>
        <TelemetryHeader />
        <TrackedMessages />
        <TrackedComposer />
      </>
    );

    await waitFor(() => {
      expect(screen.getByTestId("vault-scope-select")).toBeInTheDocument();
    });

    const baseComposerRenders = composerRenders;
    const baseListRenders = messageListRenders;

    mocks.getStatus.mockResolvedValue({
      mode: "live",
      observed_at: new Date().toISOString(),
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false,
      adapters: [],
      tool_permissions: [],
      pending_approvals: 0,
      pending_actions: 0,
      audit_events: []
    });
    mocks.getSafetyState.mockResolvedValue({
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false
    });
    await act(async () => {
      await telemetryStore.refreshStatus();
    });

    expect(composerRenders).toBe(baseComposerRenders);
    expect(messageListRenders).toBe(baseListRenders);

    fireEvent.click(screen.getByTestId("capture-screen-btn"));
    await waitFor(() => {
      expect(mocks.captureScreenRegion).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId("attachment-chip-att_screen")).toBeInTheDocument();
    });
  });
});
