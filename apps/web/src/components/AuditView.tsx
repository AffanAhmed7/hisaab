"use client";

import { useState } from "react";
import { useAuditStream } from "@/lib/useAuditStream";
import { ApiError } from "@/lib/api";
import type { AuditSummary, Finding, InterruptEvent, StepId } from "@/lib/types";

const STEPS: { id: StepId; label: string }[] = [
  { id: "preprocess", label: "Clean up the photo" },
  { id: "ocr", label: "Read the printed fields" },
  { id: "extract", label: "Structure the bill" },
  { id: "validate", label: "Check the numbers agree" },
  { id: "audit", label: "Compare with tariff and NEPRA rules" },
  { id: "explain", label: "Write the explanation" },
];

const FIELD_LABELS: Record<string, string> = {
  units_billed: "Units billed",
  present_reading: "Present reading",
  previous_reading: "Previous reading",
  total_payable: "Total payable",
};

const pkr = (n: number) => `Rs ${n.toLocaleString("en-PK", { maximumFractionDigits: 0 })}`;

type Corrections = Record<string, string | number | boolean>;

export function AuditView({ auditId }: { auditId: string }) {
  const { status, steps, findings, explanation, pending, summary, error, confirm } =
    useAuditStream(auditId);

  return (
    <main className="mx-auto grid max-w-6xl gap-10 px-5 pt-10 sm:px-8 lg:grid-cols-[20rem_1fr]">
      <aside aria-label="Audit progress" className="lg:sticky lg:top-8 lg:self-start">
        <h1 className="text-2xl font-extrabold tracking-tight">Checking your bill</h1>
        <ol className="mt-6 space-y-4" aria-live="polite">
          {STEPS.map((s, i) => {
            const st = steps[s.id];
            const waiting = s.id === "validate" && status === "waiting";
            return (
              <li key={s.id} className="grid grid-cols-[2rem_1fr] gap-3">
                <span
                  className={[
                    "grid h-8 w-8 place-items-center rounded-full border-2 text-sm font-bold",
                    st?.state === "done"
                      ? "border-ink bg-ink text-sheet"
                      : st?.state === "active" || waiting
                        ? "border-redpen text-redpen"
                        : "border-rule text-ink-soft",
                  ].join(" ")}
                  aria-hidden
                >
                  {st?.state === "done" ? "✓" : i + 1}
                </span>
                <div>
                  <p className={st ? "font-semibold" : "text-ink-soft"}>{s.label}</p>
                  {st && <p className="text-sm text-ink-soft">{st.message}</p>}
                </div>
              </li>
            );
          })}
        </ol>
      </aside>

      <section className="min-w-0 space-y-8">
        {error && (
          <p role="alert" className="rounded-md border-2 border-redpen bg-sheet p-4 font-semibold text-redpen">
            {error}
          </p>
        )}

        {status === "reconnecting" && (
          <p role="status" className="text-ink-soft">
            Connection dropped. Reconnecting; nothing you&apos;ve seen will be lost.
          </p>
        )}

        {pending && <ConfirmFields key={pending.issues.join()} payload={pending} onConfirm={confirm} />}

        {summary && <Verdict summary={summary} />}

        {findings.length > 0 && (
          <div>
            <h2 className="text-xl font-bold">What we found</h2>
            <ul className="mt-4 space-y-4">
              {findings.map((f) => (
                <FindingNote key={f.code} f={f} />
              ))}
            </ul>
          </div>
        )}

        {explanation && (
          <div className="rounded-md bg-sheet p-6 shadow-[0_1px_0_#c9d6cc]">
            <h2 className="text-xl font-bold">In plain words</h2>
            <p dir="auto" className="mt-3 max-w-[68ch] whitespace-pre-line leading-relaxed">
              {explanation}
            </p>
            {summary && <ExplanationCheck summary={summary} />}
          </div>
        )}

        {status === "connecting" || (status === "running" && findings.length === 0 && !pending) ? (
          <p className="text-ink-soft">Working on it. Each step appears on the left as it finishes.</p>
        ) : null}
      </section>
    </main>
  );
}

function Verdict({ summary }: { summary: AuditSummary }) {
  const { issues, estimated_overcharge_pkr: overcharge } = summary;
  return (
    <div className="border-l-[6px] border-ink pl-5">
      <p className="text-3xl font-extrabold tracking-tight">
        {issues === 0
          ? "This bill looks right."
          : `${issues} possible ${issues === 1 ? "issue" : "issues"} on this bill.`}
      </p>
      {overcharge ? (
        <p className="mt-1 text-lg">
          Estimated overcharge <span className="font-bold text-redpen">{pkr(overcharge)}</span>
        </p>
      ) : issues > 0 ? (
        <p className="mt-1 text-ink-soft">
          Some amounts can&apos;t be estimated until the tariff rates are verified.
        </p>
      ) : null}
    </div>
  );
}

/** Every number in the AI-written text is checked against the computed findings. */
function ExplanationCheck({ summary }: { summary: AuditSummary }) {
  const cost =
    summary.llm_cost_usd != null && summary.llm_cost_usd > 0
      ? ` This audit cost $${summary.llm_cost_usd.toFixed(4)} in AI usage.`
      : "";
  return summary.explanation_verified ? (
    <p className="mt-4 text-sm text-ink-soft">
      Every number above matches our calculations.{cost}
    </p>
  ) : (
    <p role="note" className="mt-4 text-sm font-semibold text-pencil">
      This text mentions {summary.unsupported_numbers.join(", ")}, which we didn&apos;t calculate.
      Rely on the findings above for exact figures.{cost}
    </p>
  );
}

function FindingNote({ f }: { f: Finding }) {
  const tone =
    f.severity === "high" ? "border-redpen" : f.severity === "warning" ? "border-pencil" : "border-rule";
  const tag =
    f.severity === "high" ? "Likely overcharge" : f.severity === "warning" ? "Worth checking" : "Note";
  return (
    <li className={`rounded-r-md border-l-[5px] ${tone} bg-sheet p-5 shadow-[0_1px_0_#c9d6cc]`}>
      <p
        className={`text-sm font-semibold ${f.severity === "high" ? "text-redpen" : f.severity === "warning" ? "text-pencil" : "text-ink-soft"}`}
      >
        {tag}
      </p>
      <h3 className="mt-1 text-lg font-bold">{f.title}</h3>
      <p className="mt-1 max-w-[68ch] text-ink-soft">{f.detail}</p>
      {f.estimated_overcharge_pkr ? (
        <p className="mt-2 font-bold text-redpen">{pkr(f.estimated_overcharge_pkr)}</p>
      ) : null}
      {f.citations.length > 0 && (
        <p className="mt-3 text-sm text-ink-soft">
          Source:{" "}
          {f.citations.map((c, i) => (
            <span key={i}>
              {i > 0 && "; "}
              {c.url ? (
                <a href={c.url} target="_blank" rel="noreferrer" className="underline underline-offset-2">
                  {c.source}, {c.ref}
                </a>
              ) : (
                `${c.source}, ${c.ref}`
              )}
            </span>
          ))}
        </p>
      )}
    </li>
  );
}

function ConfirmFields({
  payload,
  onConfirm,
}: {
  payload: InterruptEvent;
  onConfirm: (c: Corrections) => Promise<void>;
}) {
  const [values, setValues] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(payload.fields).map(([k, v]) => [k, v == null ? "" : String(v)])),
  );
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSending(true);
    setError(null);
    const corrections: Corrections = {};
    for (const [k, v] of Object.entries(values)) {
      if (String(payload.fields[k] ?? "") !== v) corrections[k] = /^\d+(\.\d+)?$/.test(v) ? Number(v) : v;
    }
    try {
      await onConfirm(corrections); // on success this form unmounts
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't send your check. Try again.");
      setSending(false);
    }
  }

  return (
    <form onSubmit={submit} className="rounded-md border-2 border-redpen bg-sheet p-6">
      <h2 className="text-xl font-bold">Please check these numbers on your bill</h2>
      <p className="mt-1 max-w-[60ch] text-ink-soft">
        We weren&apos;t sure we read them correctly. Fix anything that&apos;s wrong, then continue.
      </p>
      <div className="mt-5 grid gap-4 sm:grid-cols-2">
        {Object.keys(payload.fields).map((name) => (
          <label key={name} className="block">
            <span className="text-sm font-semibold">{FIELD_LABELS[name] ?? name.replaceAll("_", " ")}</span>
            <input
              inputMode="decimal"
              value={values[name]}
              onChange={(e) => setValues((v) => ({ ...v, [name]: e.target.value }))}
              className="mt-1 block w-full rounded-md border-2 border-rule bg-paper/40 px-3 py-2 text-lg font-bold"
            />
          </label>
        ))}
      </div>
      {payload.issues.length > 0 && (
        <ul className="mt-4 list-disc pl-5 text-sm text-ink-soft">
          {payload.issues.map((i) => (
            <li key={i}>{i}</li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="mt-4 font-semibold text-redpen">
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={sending}
        className="mt-5 rounded-md bg-ink px-5 py-3 font-bold text-sheet disabled:opacity-40"
      >
        {sending ? "Continuing…" : "Confirm and continue"}
      </button>
    </form>
  );
}
