import type { Match, Prediction, Side } from "./types";

export const pct = (x: number | null | undefined, digits = 1) => (x == null ? "n/a" : `${(x * 100).toFixed(digits)}%`);
export const num = (x: number | null | undefined, digits = 2) => (x == null ? "n/a" : x.toFixed(digits));

export const signed = (x: number | null | undefined, digits = 1) => (x == null ? "n/a" : `${x > 0 ? "+" : ""}${(x * 100).toFixed(digits)}%`);
export const cents = (x: number) => `${Number((x * 100).toFixed(1))}¢`;

/** Two one-decimal percentages that always add up to exactly 100. */
export function split(p: Prediction): Record<Side, string> {
  const a = Math.round((p.prob_a ?? 0.5) * 1000) / 10;
  return { a: `${a.toFixed(1)}%`, b: `${(100 - a).toFixed(1)}%` };
}

export const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
export const date = (iso: string) => new Date(iso).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" });
export const stamp = (iso: string) =>
  new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
export const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone.replaceAll("_", " ");

export const dayKey = (t: string | number) => new Date(t).toLocaleDateString("en-CA");

export function dayLabel(key: string, now: number): string {
  if (key === dayKey(now)) return "Today";
  if (key === dayKey(now + 86_400_000)) return "Tomorrow";
  return new Date(`${key}T12:00:00`).toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" });
}

export function ago(iso: string, now: number): string {
  const m = Math.max(0, Math.round((now - Date.parse(iso)) / 60_000));
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  if (m < 48 * 60) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} days ago`;
}

export function until(iso: string, now: number): string {
  const m = Math.round((Date.parse(iso) - now) / 60_000);
  if (m <= 0) return "Starting";
  if (m < 60) return `in ${m} min`;
  if (m < 48 * 60) return `in ${Math.floor(m / 60)} h ${m % 60} min`;
  return `in ${Math.round(m / 1440)} days`;
}

export const eventLine = (m: Match) => [m.event, m.stage].filter(Boolean).join(", ") || "Event not listed";
export const favouriteProb = (m: Match) =>
  m.prediction?.status === "ok" ? Math.max(m.prediction.prob_a ?? 0, m.prediction.prob_b ?? 0) : -1;

export const MODEL_NAMES: Record<string, string> = {
  elo_baseline: "Elo (baseline)",
  glicko: "Glicko",
  player_elo: "Player-based Elo",
  logistic_regression: "Logistic regression",
  random_forest: "Random forest",
  xgboost: "XGBoost",
  lightgbm: "LightGBM",
  catboost: "CatBoost",
  ensemble_boosting: "Ensemble: boosted trees",
  ensemble_all: "Ensemble: regression + trees",
  elo_only: "Elo rating alone",
  map_simulation: "Map-by-map simulation",
};
