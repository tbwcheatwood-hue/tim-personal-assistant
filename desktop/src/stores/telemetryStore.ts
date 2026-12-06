import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type {
  AdapterStatus,
  BridgeLifecycleEvent,
  BridgeStatus,
  SafetyState
} from "../types";

export interface TelemetryState {
  status: BridgeStatus | null;
  lifecycle: BridgeLifecycleEvent;
  safety: SafetyState;
  safetyBusy: boolean;
  errorBanner: string | null;
  lastPollAt: number | null;
  temuBorgAdapter: AdapterStatus | null;
  pendingTotal: number;
}

function createDefaultState(): TelemetryState {
  return {
    status: null,
    lifecycle: {
      state: "restarting",
      detail: "Connecting to local bridge...",
      restarts: 0
    },
    safety: {
      read_only_mode: true,
      actions_enabled: false,
      kill_switch: false
    },
    safetyBusy: false,
    errorBanner: null,
    lastPollAt: null,
    temuBorgAdapter: null,
    pendingTotal: 0
  };
}

let state: TelemetryState = createDefaultState();
let pollInFlight = false;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function computeDerived(st: BridgeStatus | null): {
  temuBorgAdapter: AdapterStatus | null;
  pendingTotal: number;
} {
  if (!st) {
    return { temuBorgAdapter: null, pendingTotal: 0 };
  }
  const temuBorgAdapter =
    st.adapters.find((a) => a.service_id === "temu-borg") ?? null;
  const pendingTotal = (st.pending_memory_count ?? 0) + (st.pending_action_count ?? 0);
  return { temuBorgAdapter, pendingTotal };
}

function updateState(patch: Partial<TelemetryState>): void {
  state = { ...state, ...patch };
  emit();
}

function stable<T>(previous: T, next: T): T {
  if (Object.is(previous, next)) return previous;
  try {
    if (JSON.stringify(previous) === JSON.stringify(next)) return previous;
  } catch {
    return next;
  }
  return next;
}

export const telemetryStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): TelemetryState {
    return state;
  },

  setErrorBanner(errorBanner: string | null): void {
    if (state.errorBanner === errorBanner) return;
    updateState({ errorBanner });
  },

  setLifecycle(ev: BridgeLifecycleEvent): void {
    if (
      state.lifecycle.state === ev.state &&
      state.lifecycle.detail === ev.detail &&
      state.lifecycle.restarts === ev.restarts
    ) {
      return;
    }
    updateState({ lifecycle: ev });
  },

  setSafety(safety: SafetyState): void {
    updateState({ safety });
  },

  async refreshStatus(): Promise<void> {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const [st, sf] = await Promise.all([
        bridgeApi.getStatus(),
        bridgeApi.getSafetyState()
      ]);
      const derived = computeDerived(st);
      const nextLifecycle: BridgeLifecycleEvent =
        state.lifecycle.state === "connected"
          ? state.lifecycle
          : { state: "connected", detail: null, restarts: 0 };
      const nextStatus = stable(state.status, st);
      const nextSafety = stable(state.safety, sf);
      const nextLifecycleStable = stable(state.lifecycle, nextLifecycle);
      const nextBorg = stable(state.temuBorgAdapter, derived.temuBorgAdapter);
      const unchanged =
        nextStatus === state.status &&
        nextSafety === state.safety &&
        nextLifecycleStable === state.lifecycle &&
        nextBorg === state.temuBorgAdapter &&
        derived.pendingTotal === state.pendingTotal &&
        state.errorBanner === null;
      if (unchanged) {
        state = { ...state, lastPollAt: Date.now() };
        return;
      }
      updateState({
        status: nextStatus,
        safety: nextSafety,
        lifecycle: nextLifecycleStable,
        errorBanner: null,
        lastPollAt: Date.now(),
        temuBorgAdapter: nextBorg,
        pendingTotal: derived.pendingTotal
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      updateState({
        lifecycle: { ...state.lifecycle, state: "disconnected", detail: msg }
      });
    } finally {
      pollInFlight = false;
    }
  },

  async toggleReadOnly(): Promise<void> {
    updateState({ safetyBusy: true, errorBanner: null });
    try {
      const nextReadOnly = !state.safety.read_only_mode;
      const updated = await bridgeApi.updateSafetyState({
        readOnlyMode: nextReadOnly,
        actionsEnabled: nextReadOnly ? false : state.safety.actions_enabled
      });
      updateState({ safety: updated });
      await this.refreshStatus();
    } catch (err) {
      updateState({
        errorBanner: err instanceof Error ? err.message : String(err)
      });
    } finally {
      updateState({ safetyBusy: false });
    }
  },

  async toggleActions(): Promise<void> {
    updateState({ safetyBusy: true, errorBanner: null });
    try {
      const updated = await bridgeApi.updateSafetyState({
        actionsEnabled: !state.safety.actions_enabled
      });
      updateState({ safety: updated });
      await this.refreshStatus();
    } catch (err) {
      updateState({
        errorBanner: err instanceof Error ? err.message : String(err)
      });
    } finally {
      updateState({ safetyBusy: false });
    }
  },

  async toggleKillSwitch(): Promise<void> {
    updateState({ safetyBusy: true, errorBanner: null });
    try {
      const updated = await bridgeApi.updateSafetyState({
        killSwitch: !state.safety.kill_switch
      });
      updateState({ safety: updated });
      await this.refreshStatus();
    } catch (err) {
      updateState({
        errorBanner: err instanceof Error ? err.message : String(err)
      });
    } finally {
      updateState({ safetyBusy: false });
    }
  },

  async updateSafetyPatch(patch: {
    readOnlyMode?: boolean;
    actionsEnabled?: boolean;
    killSwitch?: boolean;
  }): Promise<void> {
    const updated = await bridgeApi.updateSafetyState(patch);
    updateState({ safety: updated });
    await this.refreshStatus();
  },

  startPolling(intervalMs = 5000): () => void {
    const id = window.setInterval(() => {
      void this.refreshStatus();
    }, intervalMs);
    return () => window.clearInterval(id);
  },

  reset(): void {
    pollInFlight = false;
    state = createDefaultState();
    emit();
  }
};

export function useTelemetrySelector<T>(selector: (s: TelemetryState) => T): T {
  return useSyncExternalStore(
    telemetryStore.subscribe,
    () => selector(telemetryStore.getSnapshot()),
    () => selector(telemetryStore.getSnapshot())
  );
}
