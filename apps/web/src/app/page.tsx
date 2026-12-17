import { SevenSegment } from "@/components/SevenSegment";
import { UploadForm } from "@/components/UploadForm";

const CHECKS = [
  ["Billing period", "Readings more than 30 days apart, and whether the extra days pushed you into a costlier slab."],
  ["Meter readings", "Units billed against the difference between your previous and present reading."],
  ["Protected rates", "Whether you were moved off protected rates even though you stayed under 200 units."],
  ["Estimated bills", "Several months of identical units, a sign the meter wasn't actually read."],
  ["Totals", "Whether the printed charges add up to what you're asked to pay."],
  ["Energy charge", "Your energy charge against the NEPRA tariff in force for those dates."],
] as const;

export default function Home() {
  return (
    <main className="mx-auto max-w-6xl px-5 sm:px-8">
      <section className="grid items-center gap-10 pb-14 pt-12 md:grid-cols-[1.1fr_0.9fr] md:pt-20">
        <div>
          <h1 className="max-w-[16ch] text-5xl font-extrabold leading-[1.02] tracking-tight sm:text-6xl">
            Is your bijli bill right?
          </h1>
          <p className="mt-6 max-w-[56ch] text-lg leading-relaxed text-ink-soft">
            Photograph your WAPDA or K-Electric bill. Hisaab reads it, checks every line against
            the tariff and NEPRA&apos;s consumer rules, and tells you in Urdu or English what
            looks wrong, with the clause to quote in your complaint.
          </p>
        </div>

        {/* The memorable moment: the meter readout, corrected in red pen */}
        <figure className="rounded-[22px] border-[6px] border-ink bg-[#d8ddd3] p-4 shadow-[0_2px_0_#1f2a44]">
          <div className="rounded-lg bg-lcd px-6 pb-5 pt-4 shadow-[inset_0_2px_6px_rgba(29,42,28,.35)]">
            <div className="flex items-end justify-between text-sm font-semibold text-lcd-on/80">
              <span>kWh this bill</span>
              <span>38 days</span>
            </div>
            <div
              className="strike-redpen animate-strike mt-2"
              style={{ "--strike-left": "36%" } as React.CSSProperties}
            >
              <SevenSegment value="243" cells={5} className="h-20 w-full" label="243 units billed" />
            </div>
          </div>
          <figcaption className="flex items-baseline justify-between gap-4 px-2 pt-4">
            <span className="text-sm text-ink-soft">At a normal 30-day cycle</span>
            <span className="whitespace-nowrap text-3xl font-extrabold text-redpen">192 units</span>
          </figcaption>
          <p className="px-2 pt-1 text-sm text-ink-soft">
            Under 200, so protected rates should have applied. Sample bill.
          </p>
        </figure>
      </section>

      <UploadForm />

      <section className="mt-20 grid gap-10 md:grid-cols-[0.8fr_1.2fr]">
        <h2 className="text-3xl font-extrabold tracking-tight">What Hisaab checks</h2>
        <dl className="divide-y divide-rule border-y border-rule">
          {CHECKS.map(([term, desc]) => (
            <div key={term} className="grid gap-1 py-4 sm:grid-cols-[11rem_1fr] sm:gap-6">
              <dt className="font-bold">{term}</dt>
              <dd className="max-w-[60ch] text-ink-soft">{desc}</dd>
            </div>
          ))}
        </dl>
      </section>
    </main>
  );
}
