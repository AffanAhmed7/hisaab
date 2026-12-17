import type { Metadata } from "next";
import { AuditView } from "@/components/AuditView";

export const metadata: Metadata = {
  title: "Checking your bill · Hisaab",
  robots: { index: false }, // audit URLs are private capability links
};

export default async function AuditPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AuditView auditId={id} />;
}
