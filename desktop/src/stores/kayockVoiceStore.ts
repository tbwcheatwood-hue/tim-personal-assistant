import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type {
  KayockVoiceMode,
  KayockVoiceStatus,
  KayockVoicesResponse,
  VoiceOutputDevice
} from "../types";

export interface KayockVoiceStoreState {
  status: KayockVoiceStatus | null;
  voices: KayockVoicesResponse | null;
  outputDevices: VoiceOutputDevice[];
  loadingStatus: boolean;
  loadingVoices: boolean;
  testing: boolean;
  error: string | null;
}

function createDefaultState(): KayockVoiceStoreState {
  return {
    status: null,
    voices: null,
    outputDevices: [],
    loadingStatus: false,
    loadingVoices: false,
    testing: false,
    error: null
  };
}

let state: KayockVoiceStoreState = createDefaultState();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<KayockVoiceStoreState>): void {
  state = { ...state, ...patch };
  emit();
}

export const kayockVoiceStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): KayockVoiceStoreState {
    return state;
  },

  setOutputDevices(outputDevices: VoiceOutputDevice[]): void {
    updateState({ outputDevices });
  },

  async refreshStatus(): Promise<KayockVoiceStatus | null> {
    updateState({ loadingStatus: true, error: null });
    try {
      const status = await bridgeApi.getKayockVoiceStatus();
      updateState({
        status,
        loadingStatus: false,
        error: status.status === "healthy" ? null : status.error
      });
      return status;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({ loadingStatus: false, error: msg });
      return null;
    }
  },

  async refreshVoices(): Promise<KayockVoicesResponse | null> {
    updateState({ loadingVoices: true });
    try {
      const voices = await bridgeApi.listKayockVoices();
      updateState({
        voices,
        loadingVoices: false,
        error: voices.status === "healthy" ? state.error : voices.error
      });
      return voices;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({ loadingVoices: false, error: msg });
      return null;
    }
  },

  async refreshAll(): Promise<void> {
    await Promise.all([this.refreshStatus(), this.refreshVoices()]);
  },

  async testConnection(
    mode?: KayockVoiceMode,
    baseUrl?: string
  ): Promise<KayockVoiceStatus | null> {
    updateState({ testing: true, error: null });
    try {
      const status = await bridgeApi.testKayockVoiceConnection({ mode, baseUrl });
      updateState({
        status,
        testing: false,
        error: status.status === "healthy" ? null : status.error
      });
      if (status.status === "healthy") {
        void this.refreshVoices();
      }
      return status;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({ testing: false, error: msg });
      return null;
    }
  },

  reset(): void {
    state = createDefaultState();
    emit();
  }
};

export function useKayockVoiceSelector<T>(selector: (s: KayockVoiceStoreState) => T): T {
  return useSyncExternalStore(
    kayockVoiceStore.subscribe,
    () => selector(kayockVoiceStore.getSnapshot()),
    () => selector(kayockVoiceStore.getSnapshot())
  );
}
