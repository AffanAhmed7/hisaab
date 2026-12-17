import Link from "next/link";

export default function NotFound() {
  return (
    <main className="mx-auto max-w-6xl px-5 pt-16 sm:px-8">
      <h1 className="text-3xl font-extrabold tracking-tight">We couldn&apos;t find that page.</h1>
      <p className="mt-3 max-w-[60ch] text-ink-soft">
        Audit links expire after a few hours, and we don&apos;t keep your bill after that.
      </p>
      <Link
        href="/"
        className="mt-6 inline-block rounded-md bg-ink px-5 py-3 font-bold text-sheet"
      >
        Check a bill
      </Link>
    </main>
  );
}
