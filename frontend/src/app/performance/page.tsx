import type { Metadata } from "next";
import { PerformanceView } from "./view";

export const metadata: Metadata = { title: "Model performance" };

export default function Page() {
  return <PerformanceView />;
}
