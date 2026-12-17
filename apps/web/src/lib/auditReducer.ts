import type { AuditEvent, AuditSummary, Finding, InterruptEvent, StepId } from "./types";

export type StepState = { message: string; state: "active" | "done" };

export type AuditState = {
  /** connecting → running ⇄ waiting → done | error. `reconnecting` is transient. */
  status: "connecting" | "running" | "reconnecting" | "waiting" | "done" | "error";
  steps: Partial<Record<StepId, StepState>>;
  findings: Finding[];
  explanation: string;
  pending: InterruptEvent | null;
  summary: AuditSummary | null;
  error: string | null;
  /** Highest SSE id applied. Events at or below it are replays and are ignored. */
  lastEventId: number;
};

export type AuditAction =
  | { kind: "event"; id: number; event: AuditEvent }
  | { kind: "connection-lost" }
  | { kind: "connection-failed"; message: string }
  | { kind: "resumed" };

export const initialAuditState: AuditState = {
  status: "connecting",
  steps: {},
  findings: [],
  explanation: "",
  pending: null,
  summary: null,
  error: null,
  lastEventId: 0,
};

function settleSteps(steps: AuditState["steps"], except?: StepId): AuditState["steps"] {
  const next: AuditState["steps"] = {};
  for (const [k, v] of Object.entries(steps) as [StepId, StepState][]) {
    next[k] = k === except ? v : { ...v, state: "done" };
  }
  return next;
}

function applyEvent(s: AuditState, e: AuditEvent): AuditState {
  switch (e.type) {
    case "progress":
      return {
        ...s,
        status: "running",
        steps: { ...settleSteps(s.steps), [e.node]: { message: e.message, state: "active" } },
      };
    case "finding":
      return { ...s, findings: [...s.findings, e.finding] };
    case "token":
      return { ...s, explanation: s.explanation + e.text };
    case "interrupt":
      return { ...s, status: "waiting", pending: e };
    case "done":
      return { ...s, status: "done", summary: e.summary, pending: null, steps: settleSteps(s.steps) };
    case "error":
      return { ...s, status: "error", error: e.message, pending: null };
  }
}

/**
 * Pure and idempotent: the server replays from `Last-Event-ID` after any reconnect, and React
 * strict mode mounts effects twice, so the same event may arrive more than once.
 */
export function auditReducer(s: AuditState, a: AuditAction): AuditState {
  switch (a.kind) {
    case "event":
      if (a.id <= s.lastEventId) return s;
      return { ...applyEvent(s, a.event), lastEventId: a.id };
    case "connection-lost":
      return s.status === "done" || s.status === "error" ? s : { ...s, status: "reconnecting" };
    case "connection-failed":
      return { ...s, status: "error", error: a.message };
    case "resumed":
      return { ...s, status: "running", pending: null };
  }
}

export const isTerminal = (s: AuditState) => s.status === "done" || s.status === "error";
