"use client";

import { useCallback, useEffect, useState } from "react";

const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
/** API mode reads `${API}/slate`; static mode reads `${BASE}/data-files/slate.json` written by the exporter. */
const API = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "");

const urlFor = (path: string) => (API ? `${API}/${path}` : `${BASE_PATH}/data-files/${path}.json`);

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  missing: boolean;
  reload: () => void;
}

export function useData<T>(path: string | null, everySeconds = 60): Loaded<T> {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string | null; missing: boolean }>({
    path: null, data: null, error: null, missing: false,
  });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!path) return;
    const abort = new AbortController();
    const load = async () => {
      try {
        const r = await fetch(urlFor(path), { signal: abort.signal, cache: "no-cache" });
        if (r.status === 404) {
          setState({ path, data: null, error: null, missing: true });
          return;
        }
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        setState({ path, data: (await r.json()) as T, error: null, missing: false });
      } catch (e) {
        if (abort.signal.aborted) return;
        const message = e instanceof Error ? e.message : "request failed";
        // Keep showing the last good data for this page; the banner says it could not be refreshed.
        setState((s) => ({ path, data: s.path === path ? s.data : null, error: message, missing: false }));
      }
    };
    load();
    const timer = setInterval(() => document.visibilityState === "visible" && load(), everySeconds * 1000);
    return () => {
      abort.abort();
      clearInterval(timer);
    };
  }, [path, everySeconds, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  const current = state.path === path;
  return { data: current ? state.data : null, error: current ? state.error : null, missing: current && state.missing, reload };
}

/** Current time, refreshed every 30 seconds, so countdowns and "started" labels stay right. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  return now;
}
