import type { Metadata } from "next";
import { Noto_Nastaliq_Urdu, Public_Sans } from "next/font/google";
import Link from "next/link";
import "./globals.css";

const publicSans = Public_Sans({ subsets: ["latin"], variable: "--font-public-sans" });
const nastaliq = Noto_Nastaliq_Urdu({
  subsets: ["arabic"],
  weight: ["400", "700"],
  variable: "--font-nastaliq",
});

export const metadata: Metadata = {
  title: "Hisaab: check your electricity bill",
  description:
    "Upload your WAPDA or K-Electric bill. Hisaab checks it against the tariff and NEPRA rules and drafts your complaint.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${publicSans.variable} ${nastaliq.variable}`}>
      <body className="min-h-dvh font-sans antialiased">
        <header className="mx-auto flex max-w-6xl items-baseline gap-3 px-5 pt-6 sm:px-8">
          <Link href="/" className="flex items-baseline gap-3 rounded-sm">
            <span className="text-2xl font-extrabold tracking-tight">Hisaab</span>
            <span lang="ur" dir="rtl" className="font-urdu text-xl leading-none text-ink-soft">
              حساب
            </span>
          </Link>
        </header>
        {children}
        <footer className="mx-auto max-w-6xl px-5 pb-10 pt-16 text-sm text-ink-soft sm:px-8">
          Hisaab gives information, not legal advice. You decide whether to file a complaint.
        </footer>
      </body>
    </html>
  );
}
