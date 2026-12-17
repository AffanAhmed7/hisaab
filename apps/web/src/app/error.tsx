"use client";

import { useEffect } from "react";

export default function Error({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="mx-auto max-w-6xl px-5 pt-16 sm:px-8">
      <h1 className="text-3xl font-extrabold tracking-tight">This page stopped working.</h1>
      <p className="mt-3 max-w-[60ch] text-ink-soft">
        Your bill wasn&apos;t affected. Try again, or start a new check from the home page.
        {error.digest && <> Reference: {error.digest}.</>}
      </p>
      <button
        type="button"
        onClick={reset}
        className="mt-6 rounded-md bg-ink px-5 py-3 font-bold text-sheet"
      >
        Try again
      </button>
    </main>
  );
}
