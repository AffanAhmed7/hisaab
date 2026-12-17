"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { ApiError, createAudit } from "@/lib/api";
import { compressImage } from "@/lib/compressImage";

export function UploadForm() {
  const router = useRouter();
  const [file, setFile] = useState<File | null>(null);
  const [language, setLanguage] = useState("English");
  const [busy, setBusy] = useState<"compress" | "upload" | "sample" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function start(kind: "upload" | "sample") {
    setError(null);
    try {
      let image: Blob | null = null;
      if (kind === "upload" && file) {
        setBusy("compress");
        // Fall back to the original if the browser can't decode it; the server re-checks anyway.
        image = await compressImage(file).catch(() => file);
      }
      setBusy(kind);
      const { audit_id } = await createAudit({ image, language });
      router.push(`/audits/${audit_id}`);
    } catch (e) {
      setError(
        e instanceof ApiError
          ? e.message
          : "Couldn't reach the Hisaab server. Check your connection and that the API is running.",
      );
      setBusy(null);
    }
  }

  return (
    <section aria-labelledby="upload-title" className="relative">
      <div className="perforated h-2" aria-hidden />
      <div className="rounded-b-md bg-sheet px-5 py-8 shadow-[0_1px_0_#c9d6cc] sm:px-8">
        <h2 id="upload-title" className="text-xl font-bold">
          Check a bill
        </h2>
        <div className="mt-5 grid gap-5 md:grid-cols-[1fr_auto_auto] md:items-end">
          <label className="block">
            <span className="text-sm font-semibold">Photo of the bill (front side)</span>
            <input
              type="file"
              accept="image/jpeg,image/png,image/webp"
              capture="environment"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="mt-2 block w-full rounded-md border-2 border-dashed border-rule bg-paper/40 p-3 text-sm file:mr-4 file:rounded file:border-0 file:bg-ink file:px-3 file:py-2 file:font-semibold file:text-sheet"
            />
          </label>
          <label className="block">
            <span className="text-sm font-semibold">Explain in</span>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="mt-2 block rounded-md border-2 border-rule bg-sheet px-3 py-2.5"
            >
              <option>English</option>
              <option value="Urdu">اردو (Urdu)</option>
            </select>
          </label>
          <button
            type="button"
            disabled={!file || busy !== null}
            onClick={() => start("upload")}
            className="rounded-md bg-ink px-5 py-3 font-bold text-sheet disabled:cursor-not-allowed disabled:opacity-40"
          >
            {busy === "compress" ? "Preparing photo…" : busy === "upload" ? "Uploading…" : "Check my bill"}
          </button>
        </div>
        <p className="mt-5 text-sm text-ink-soft">
          No bill handy?{" "}
          <button
            type="button"
            onClick={() => start("sample")}
            disabled={busy !== null}
            className="font-semibold text-ink underline decoration-redpen decoration-2 underline-offset-4"
          >
            {busy === "sample" ? "Opening sample…" : "Try a sample LESCO bill"}
          </button>
        </p>
        {error && (
          <p role="alert" className="mt-4 font-semibold text-redpen">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}
