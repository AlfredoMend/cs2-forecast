import type { Metadata } from "next";
import { Suspense } from "react";
import { MatchView } from "./view";

export const metadata: Metadata = { title: "Match analysis" };

export default function Page() {
  return (
    <Suspense fallback={<div className="h-64 animate-pulse rounded-lg bg-panel" />}>
      <MatchView />
    </Suspense>
  );
}
