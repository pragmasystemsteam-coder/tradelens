"use client";

import { use } from "react";

import { ReceiptPage } from "@/features/billing/ReceiptPage";

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ReceiptPage id={id} />;
}
