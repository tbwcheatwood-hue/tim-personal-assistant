import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type { AlertItem, DailyBriefingResponse } from "../types";

export interface AlertStoreState {
  activeAlerts: AlertItem[];
  quietHoursActive: boolean;
  lastCheckedAt: string | null;
  briefing: DailyBriefingResponse | null;
  briefingLoading: boolean;
  briefingError: string | null;
}

function createDefaultState(): AlertStoreState {
  return {
    activeAlerts: [],
    quietHoursActive: false,
    lastCheckedAt: null,
    briefing: null,
    briefingLoading: false,
    briefingError: null
  };
}

let state: AlertStoreState = createDefaultState();
let checkInFlight = false;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<AlertStoreState>): void {
  state = { ...state, ...patch };
  emit();
}

export const alertStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): AlertStoreState {
    return state;
  },

  async checkNow(force = false): Promise<void> {
    if (checkInFlight) return;
    checkInFlight = true;
    try {
      const res = await bridgeApi.checkAlerts(force);
      if (!res) return;
      updateState({
        activeAlerts: Array.isArray(res.active_alerts) ? res.active_alerts : [],
        quietHoursActive: Boolean(res.quiet_hours_active),
        lastCheckedAt: res.observed_at ?? null
      });
      if (Array.isArray(res.triggered)) {
        for (const alert of res.triggered) {
          void bridgeApi.sendDesktopNotification(alert.title, alert.body).catch(() => {});
        }
      }
      if (res.briefing_due) {
        await this.refreshBriefing(res.briefing_date ?? undefined, true);
      }
    } catch {
      // Non-fatal background check
    } finally {
      checkInFlight = false;
    }
  },

  async refreshBriefing(date?: string, notify = false): Promise<void> {
    updateState({ briefingLoading: true, briefingError: null });
    try {
      const res = await bridgeApi.getDailyBriefing(date);
      updateState({
        briefing: res,
        briefingLoading: false,
        briefingError: null
      });
      if (notify && res?.speech_text) {
        void bridgeApi
          .sendDesktopNotification(`Daily Briefing (${res.date})`, res.speech_text.slice(0, 220))
          .catch(() => {});
      }
    } catch (err) {
      updateState({
        briefingLoading: false,
        briefingError: err instanceof Error ? err.message : String(err)
      });
    }
  },

  startPolling(intervalMs = 60_000): () => void {
    const id = window.setInterval(() => {
      void this.checkNow(false);
    }, intervalMs);
    return () => window.clearInterval(id);
  },

  reset(): void {
    checkInFlight = false;
    state = createDefaultState();
    emit();
  }
};

export function useAlertSelector<T>(selector: (s: AlertStoreState) => T): T {
  return useSyncExternalStore(
    alertStore.subscribe,
    () => selector(alertStore.getSnapshot()),
    () => selector(alertStore.getSnapshot())
  );
}
