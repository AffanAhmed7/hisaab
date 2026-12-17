"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";
import { API_URL, resumeAudit } from "./api";
import { auditReducer, initialAuditState } from "./auditReducer";
import { EVENT_TYPES, type AuditEvent } from "./types";

/**
 * One long-lived SSE subscription per audit. The server keeps the stream open through the
 * human-review pause, so resuming is just a POST: progress continues on the same connection.
 * If the network drops, EventSource reconnects by itself and sends `Last-Event-ID`; the server
 * replays only what was missed. We close the stream ourselves only at `done`/`error`.
 */
export function useAuditStream(auditId: string) {
  const [state, dispatch] = useReducer(auditReducer, initialAuditState);
  const lastId = useRef(0); // survives strict-mode remounts, unlike the EventSource

  useEffect(() => {
    // `after` covers a fresh EventSource (e.g. strict-mode remount) that has no Last-Event-ID yet.
    const url = `${API_URL}/api/audits/${encodeURIComponent(auditId)}/events?after=${lastId.current}`;
    const es = new EventSource(url);

    const onEvent = (e: MessageEvent<string>) => {
      const event = JSON.parse(e.data) as AuditEvent;
      const id = Number(e.lastEventId);
      lastId.current = Math.max(lastId.current, id);
      dispatch({ kind: "event", id, event });
      if (event.type === "done" || event.type === "error") es.close();
    };

    // The server's `event: error` and the browser's own connection `error` share a name:
    // only ours carries data.
    const onError = (e: Event) => {
      if (e instanceof MessageEvent && typeof e.data === "string") return onEvent(e);
      if (es.readyState === EventSource.CLOSED) {
        dispatch({
          kind: "connection-failed",
          message: "Can't reach the Hisaab server. Check that the API is running, then reload.",
        });
      } else {
        dispatch({ kind: "connection-lost" }); // the browser is already retrying
      }
    };

    for (const t of EVENT_TYPES) if (t !== "error") es.addEventListener(t, onEvent);
    es.addEventListener("error", onError);
    return () => es.close();
  }, [auditId]);

  const confirm = useCallback(
    async (corrections: Record<string, string | number | boolean>) => {
      await resumeAudit(auditId, corrections);
      dispatch({ kind: "resumed" });
    },
    [auditId],
  );

  return { ...state, confirm };
}
