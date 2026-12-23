import { ReceiptPage } from "@/features/billing/ReceiptPage";

export const metadata = { title: "Receipt · TradeLens" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ReceiptPage id={id} />;
}
