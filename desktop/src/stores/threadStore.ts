import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type { ChatThreadSummary, ThreadExportResult } from "../types";
import { chatStore } from "./chatStore";

export interface ThreadStoreState {
  threads: ChatThreadSummary[];
  searchQuery: string;
  loading: boolean;
  error: string | null;
  activeThreadId: string | null;
  lastExport: ThreadExportResult | null;
}

function createDefaultState(): ThreadStoreState {
  return {
    threads: [],
    searchQuery: "",
    loading: false,
    error: null,
    activeThreadId: null,
    lastExport: null
  };
}

let state: ThreadStoreState = createDefaultState();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<ThreadStoreState>): void {
  state = { ...state, ...patch };
  emit();
}

export const threadStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): ThreadStoreState {
    return state;
  },

  setActiveThreadId(activeThreadId: string | null): void {
    if (state.activeThreadId === activeThreadId) return;
    updateState({ activeThreadId });
  },

  setSearchQuery(searchQuery: string): void {
    if (state.searchQuery === searchQuery) return;
    updateState({ searchQuery });
    void this.refreshThreads(searchQuery);
  },

  async refreshThreads(queryOverride?: string): Promise<void> {
    const q = queryOverride !== undefined ? queryOverride : state.searchQuery;
    updateState({ loading: true, error: null });
    try {
      const res = await bridgeApi.listThreads({ query: q, limit: 100 });
      if (res && Array.isArray(res.threads)) {
        updateState({ threads: res.threads, loading: false });
      } else {
        updateState({ loading: false });
      }
    } catch (err) {
      updateState({
        loading: false,
        error: err instanceof Error ? err.message : String(err)
      });
    }
  },

  async createNewThread(): Promise<void> {
    try {
      const snap = chatStore.getSnapshot();
      const created = await bridgeApi.createThread({
        title: "New Chat",
        provider: snap.provider,
        model: snap.model
      });
      if (created?.thread_id) {
        chatStore.loadThread({
          ...created,
          messages: []
        });
        updateState({ activeThreadId: created.thread_id, lastExport: null });
        await this.refreshThreads();
        return;
      }
    } catch {
      // Fallback to local session reset if bridge is offline
    }
    chatStore.newSession();
    updateState({ activeThreadId: null, lastExport: null });
  },

  async selectThread(threadId: string): Promise<void> {
    updateState({ error: null, lastExport: null });
    try {
      const detail = await bridgeApi.getThread(threadId);
      if (detail) {
        chatStore.loadThread(detail);
        updateState({ activeThreadId: detail.thread_id });
      }
    } catch (err) {
      updateState({ error: err instanceof Error ? err.message : String(err) });
    }
  },

  async renameThread(threadId: string, title: string): Promise<void> {
    const cleaned = title.trim();
    if (!cleaned) return;
    try {
      await bridgeApi.updateThread({ threadId, title: cleaned });
      await this.refreshThreads();
    } catch (err) {
      updateState({ error: err instanceof Error ? err.message : String(err) });
    }
  },

  async togglePin(threadId: string, currentPinned: boolean): Promise<void> {
    try {
      await bridgeApi.updateThread({ threadId, pinned: !currentPinned });
      await this.refreshThreads();
    } catch (err) {
      updateState({ error: err instanceof Error ? err.message : String(err) });
    }
  },

  async deleteThread(threadId: string): Promise<void> {
    try {
      await bridgeApi.deleteThread(threadId);
      if (state.activeThreadId === threadId) {
        chatStore.newSession();
        updateState({ activeThreadId: null });
      }
      await this.refreshThreads();
    } catch (err) {
      updateState({ error: err instanceof Error ? err.message : String(err) });
    }
  },

  async exportThread(threadId: string, format: "markdown" | "json" = "markdown"): Promise<void> {
    try {
      const exported = await bridgeApi.exportThread(threadId, format);
      updateState({ lastExport: exported });
    } catch (err) {
      updateState({ error: err instanceof Error ? err.message : String(err) });
    }
  },

  dismissExport(): void {
    updateState({ lastExport: null });
  },

  reset(): void {
    state = createDefaultState();
    emit();
  }
};

export function useThreadSelector<T>(selector: (s: ThreadStoreState) => T): T {
  return useSyncExternalStore(
    threadStore.subscribe,
    () => selector(threadStore.getSnapshot()),
    () => selector(threadStore.getSnapshot())
  );
}
