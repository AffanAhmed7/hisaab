import type { CreatedAudit } from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** An RFC 9457 problem+json error from the API, with a message fit to show a person. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function toApiError(res: Response, fallback: string): Promise<ApiError> {
  const body = (await res.json().catch(() => null)) as { detail?: unknown; title?: string } | null;
  const detail = typeof body?.detail === "string" ? body.detail : fallback;
  return new ApiError(res.status, detail, body?.title);
}

export async function createAudit(
  opts: { image?: Blob | null; language: string },
  signal?: AbortSignal,
): Promise<CreatedAudit> {
  const body = new FormData();
  if (opts.image) body.append("bill", opts.image, "bill.jpg");
  body.append("language", opts.language);
  const res = await fetch(`${API_URL}/api/audits`, { method: "POST", body, signal });
  if (!res.ok) throw await toApiError(res, `Upload failed (${res.status})`);
  return (await res.json()) as CreatedAudit;
}

export async function resumeAudit(
  id: string,
  corrections: Record<string, string | number | boolean>,
): Promise<void> {
  const res = await fetch(`${API_URL}/api/audits/${encodeURIComponent(id)}/resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ corrections }),
  });
  if (!res.ok) throw await toApiError(res, `Couldn't send your check (${res.status})`);
}
