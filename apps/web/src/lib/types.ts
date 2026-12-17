/**
 * Domain types, derived from the API's OpenAPI document (`npm run gen:api`).
 * Never hand-edit shapes here: change the Pydantic model, regenerate, and the compiler
 * shows every place the frontend has to follow.
 */
import type { components } from "./api.gen";

type Schemas = components["schemas"];

export type Finding = Schemas["Finding"];
export type Citation = Schemas["Citation"];
export type Severity = Schemas["Severity"];
export type AuditSummary = Schemas["AuditSummary"];
export type AuditSnapshot = Schemas["AuditSnapshot"];
export type CreatedAudit = Schemas["CreatedAudit"];

export type ProgressEvent = Schemas["ProgressEvent"];
export type FindingEvent = Schemas["FindingEvent"];
export type TokenEvent = Schemas["TokenEvent"];
export type InterruptEvent = Schemas["InterruptEvent"];
export type DoneEvent = Schemas["DoneEvent"];
export type ErrorEvent = Schemas["ErrorEvent"];

/** Discriminated on `type`, which is also the SSE `event:` name. */
export type AuditEvent =
  | ProgressEvent
  | FindingEvent
  | TokenEvent
  | InterruptEvent
  | DoneEvent
  | ErrorEvent;

export type StepId = ProgressEvent["node"];

export const EVENT_TYPES = [
  "progress",
  "finding",
  "token",
  "interrupt",
  "done",
  "error",
] as const satisfies readonly AuditEvent["type"][];
