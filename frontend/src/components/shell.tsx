"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const LINKS = [
  ["/", "Matches"],
  ["/market/", "Market"],
  ["/results/", "Results"],
  ["/performance/", "Performance"],
  ["/data/", "Data"],
] as const;

export function Header() {
  const path = usePathname();
  return (
    <header className="sticky top-0 z-20 border-b border-line bg-ground/95 backdrop-blur">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-8 px-4 sm:px-6">
        <Link href="/" className="flex h-14 items-center gap-2 font-display text-xl font-bold tracking-wide">
          <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
            <circle cx="11" cy="11" r="7" fill="none" stroke="var(--color-mark)" strokeWidth="2" />
            <path d="M11 0v6M11 16v6M0 11h6M16 11h6" stroke="var(--color-mark)" strokeWidth="2" />
          </svg>
          CS2 Forecast
        </Link>
        <nav aria-label="Main" className="-mb-px flex gap-5 overflow-x-auto text-sm font-medium">
          {LINKS.map(([href, label]) => {
            const active = href === "/" ? path === "/" || path.startsWith("/match/") : path.startsWith(href.slice(0, -1));
            return (
              <Link key={href} href={href} aria-current={active ? "page" : undefined}
                className={`flex h-10 items-center border-b-2 sm:h-14 ${active ? "border-mark text-ink" : "border-transparent text-soft hover:text-ink"}`}>
                {label}
              </Link>
            );
          })}
        </nav>
      </div>
    </header>
  );
}

export function Footer() {
  return (
    <footer className="border-t border-line text-sm text-dim">
      <div className="mx-auto flex max-w-6xl flex-col gap-1 px-4 py-6 sm:px-6">
        <p>Probabilities are estimates, not guarantees. A 70% favorite loses about three times in ten.</p>
        <p>
          Data: Polymarket public API, ektarr (CC BY-SA 4.0), griffindesroches (MIT), Valve Regional Standings. Not affiliated with Valve or any
          league. <Link href="/data/" className="underline underline-offset-2 hover:text-ink">Sources and freshness</Link>
        </p>
      </div>
    </footer>
  );
}
