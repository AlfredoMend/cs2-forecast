"use client";

import { useEffect, useState } from "react";
import type { MarketPrice, Match, Side } from "./types";

const LIVE = "https://gamma-api.polymarket.com/markets";

export interface Value {
  side: Side;
  prob: number;
  /** Price of one share that pays $1 if the team wins. */
  price: number;
  /** The same with the taker fee: also the win rate needed to break even. */
  cost: number;
  ev: number;
}

export const withFee = (price: number, rate: number) => price + rate * price * (1 - price);

/** Both sides of a match at the given prices. Buying team B costs one minus the bid for team A. */
export function values(probA: number, q: MarketPrice): Record<Side, Value> {
  const side = (s: Side, prob: number, price: number): Value => {
    const cost = withFee(price, q.fee_rate);
    return { side: s, prob, price, cost, ev: prob / cost - 1 };
  };
  return { a: side("a", probA, q.ask), b: side("b", 1 - probA, 1 - q.bid) };
}

export const better = (v: Record<Side, Value>) => (v.a.ev >= v.b.ev ? v.a : v.b);
export const isThin = (q: MarketPrice) => q.ask - q.bid >= 0.08 || q.liquidity < 1000;
export const isOpen = (m: Match, now: number) => m.status === "scheduled" && Date.parse(m.start) > now;

interface LiveMarket {
  id: string;
  bestBid?: number;
  bestAsk?: number;
  acceptingOrders?: boolean;
  feesEnabled?: boolean;
  feeSchedule?: { rate: number; exponent: number } | null;
  liquidityNum?: number;
}

/** Current prices straight from the public API. A market that cannot be traded right now maps to null. */
export function useLivePrices(matches: Match[]) {
  const ids = [...new Set(matches.flatMap((m) => (m.market ? [m.market.id] : [])))].sort().join(",");
  const [state, setState] = useState<{ prices: Record<string, MarketPrice | null>; failed: boolean }>({ prices: {}, failed: false });

  useEffect(() => {
    if (!ids) return;
    const abort = new AbortController();
    const load = async () => {
      try {
        const query = new URLSearchParams([...ids.split(",").map((id) => ["id", id]), ["limit", "100"]]);
        const r = await fetch(`${LIVE}?${query}`, { signal: abort.signal });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const as_of = new Date().toISOString();
        const prices: Record<string, MarketPrice | null> = {};
        for (const x of (await r.json()) as LiveMarket[]) {
          const bid = x.bestBid ?? 0, ask = x.bestAsk ?? 1;
          const known = !x.feesEnabled || x.feeSchedule?.exponent === 1;
          prices[x.id] = x.acceptingOrders && known && 0 < bid && bid < ask && ask < 1
            ? { id: x.id, slug: "", bid, ask, fee_rate: x.feesEnabled ? x.feeSchedule!.rate : 0, liquidity: x.liquidityNum ?? 0, as_of } : null;
        }
        setState({ prices, failed: false });
      } catch {
        if (!abort.signal.aborted) setState((s) => ({ ...s, failed: true }));
      }
    };
    load();
    const timer = setInterval(() => document.visibilityState === "visible" && load(), 60_000);
    return () => {
      abort.abort();
      clearInterval(timer);
    };
  }, [ids]);

  /** Live price if there is one, otherwise the one stored with the last site update. */
  const priceOf = (m: Match): MarketPrice | null => (m.market && m.market.id in state.prices ? state.prices[m.market.id] : m.market);
  return { priceOf, failed: state.failed };
}
