import { describe, expect, it } from "vitest";
import { auditReducer, initialAuditState, type AuditAction, type AuditState } from "./auditReducer";
import type { AuditEvent, Finding } from "./types";

const finding: Finding = {
  code: "SLAB_PUSH",
  severity: "high",
  title: "Long billing period pushed you into a higher slab",
  detail: "…",
  evidence: {},
  estimated_overcharge_pkr: null,
  citations: [],
  confidence: 1,
};

const ev = (id: number, event: AuditEvent): AuditAction => ({ kind: "event", id, event });
const run = (actions: AuditAction[], from: AuditState = initialAuditState) =>
  actions.reduce(auditReducer, from);

describe("auditReducer", () => {
  it("advances steps, marking the previous one done", () => {
    const s = run([
      ev(1, { type: "progress", node: "ocr", message: "reading" }),
      ev(2, { type: "progress", node: "extract", message: "structuring" }),
    ]);
    expect(s.steps.ocr?.state).toBe("done");
    expect(s.steps.extract).toEqual({ message: "structuring", state: "active" });
    expect(s.status).toBe("running");
  });

  it("ignores replayed events, so reconnects never duplicate findings", () => {
    const once = run([ev(1, { type: "finding", finding }), ev(2, { type: "token", text: "Hi" })]);
    const replayed = run([ev(1, { type: "finding", finding }), ev(2, { type: "token", text: "Hi" })], once);
    expect(replayed.findings).toHaveLength(1);
    expect(replayed.explanation).toBe("Hi");
    expect(replayed).toBe(once); // no new object: React skips the re-render
  });

  it("pauses at an interrupt and continues after resume on the same stream", () => {
    const paused = run([ev(1, { type: "interrupt", issues: ["low confidence"], fields: { units_billed: 243 } })]);
    expect(paused.status).toBe("waiting");
    const resumed = run([{ kind: "resumed" }, ev(2, { type: "progress", node: "audit", message: "checking" })], paused);
    expect(resumed.pending).toBeNull();
    expect(resumed.status).toBe("running");
  });

  it("finishes with a summary and settles every step", () => {
    const s = run([
      ev(1, { type: "progress", node: "explain", message: "writing" }),
      ev(2, {
        type: "done",
        summary: {
          findings: 1,
          issues: 1,
          estimated_overcharge_pkr: null,
          explanation_verified: true,
          unsupported_numbers: [],
          llm_cost_usd: null,
        },
      }),
    ]);
    expect(s.status).toBe("done");
    expect(s.steps.explain?.state).toBe("done");
  });

  it("treats a dropped connection as transient, but not after the audit ended", () => {
    expect(run([{ kind: "connection-lost" }]).status).toBe("reconnecting");
    const done = run([ev(1, { type: "error", code: "x", message: "failed" })]);
    expect(run([{ kind: "connection-lost" }], done).status).toBe("error");
  });
});
