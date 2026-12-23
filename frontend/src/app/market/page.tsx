import type { Metadata } from "next";
import { MarketView } from "./view";

export const metadata: Metadata = { title: "Model vs market" };

export default function Page() {
  return <MarketView />;
}
