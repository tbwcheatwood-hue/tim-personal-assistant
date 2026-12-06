import { useSyncExternalStore } from "react";
import { bridgeApi } from "../api";
import type { ActionApproval, MemoryProposal } from "../types";
import { telemetryStore } from "./telemetryStore";

export interface ApprovalState {
  proposals: MemoryProposal[];
  actions: ActionApproval[];
  loading: boolean;
}

function createDefaultState(): ApprovalState {
  return {
    proposals: [],
    actions: [],
    loading: false
  };
}

let state: ApprovalState = createDefaultState();
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

function updateState(patch: Partial<ApprovalState>): void {
  state = { ...state, ...patch };
  emit();
}

export const approvalStore = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  getSnapshot(): ApprovalState {
    return state;
  },

  async refreshQueue(): Promise<void> {
    updateState({ loading: true });
    try {
      const [memRes, actRes] = await Promise.all([
        bridgeApi.getMemoryProposals("pending"),
        bridgeApi.getActionApprovals("all")
      ]);
      updateState({
        proposals: memRes.proposals,
        actions: actRes.approvals,
        loading: false
      });
    } catch {
      updateState({ loading: false });
    }
  },

  async decideMemory(
    proposalId: string,
    decision: "approve" | "reject",
    note: string
  ): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      await bridgeApi.decideMemoryProposal({ proposalId, decision, decisionNote: note });
      await Promise.all([this.refreshQueue(), telemetryStore.refreshStatus()]);
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async approveAndExecuteAction(approvalId: string): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      await bridgeApi.approveAndExecuteAction(approvalId);
      await Promise.all([this.refreshQueue(), telemetryStore.refreshStatus()]);
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async rejectAction(approvalId: string): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      await bridgeApi.rejectAction(approvalId);
      await Promise.all([this.refreshQueue(), telemetryStore.refreshStatus()]);
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  async cancelAction(approvalId: string, actorId: string): Promise<void> {
    telemetryStore.setErrorBanner(null);
    try {
      await bridgeApi.cancelAction(approvalId, actorId);
      await Promise.all([this.refreshQueue(), telemetryStore.refreshStatus()]);
    } catch (err) {
      telemetryStore.setErrorBanner(err instanceof Error ? err.message : String(err));
    }
  },

  reset(): void {
    state = createDefaultState();
    emit();
  }
};

export function useApprovalSelector<T>(selector: (s: ApprovalState) => T): T {
  return useSyncExternalStore(
    approvalStore.subscribe,
    () => selector(approvalStore.getSnapshot()),
    () => selector(approvalStore.getSnapshot())
  );
}
