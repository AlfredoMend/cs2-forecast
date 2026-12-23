export type Side = "a" | "b";
export type Level = "High" | "Medium" | "Low";

export interface Team {
  name: string;
  logo: string | null;
}

export interface Factor {
  name: string;
  favors: Side;
  effect: number;
  evidence: string;
}

export interface PlayerRow {
  nick: string;
  matches?: number;
  rating?: number | null;
  recent_rating?: number | null;
  kd?: number | null;
  adr?: number | null;
  kast?: number | null;
  last_stats?: string | null;
}

export interface RecentMatch {
  date: string;
  opponent: string;
  won: boolean;
  score: [number, number] | null;
  best_of: number | null;
  event: string | null;
  expected: number;
}

export interface Form {
  n: number;
  wins: number;
  /** Wins the ratings expected against the same opponents. Missing in older versions. */
  expected?: number;
}

export interface TeamBlock {
  matches_known: number;
  win_rate: number | null;
  strength: number;
  elo: number;
  vrs_rank: number | null;
  vrs_as_of: string | null;
  form: Record<string, Form | undefined>;
  vs_top30: { n: number; wins: number };
  opponent_strength: number;
  trend?: number;
  consistency: number;
  last_match: string;
  days_idle: number;
  matches_30d: number;
  lineup: { players: PlayerRow[]; seen: string | null; new_faces: number; rating?: number; together?: Form } | null;
  recent: RecentMatch[];
}

export interface MapRow {
  map: string;
  prob_a: number;
  play: number;
  a_played: number;
  a_wins: number;
  a_recent_n: number;
  a_recent_wins: number;
  b_played: number;
  b_wins: number;
  b_recent_n: number;
  b_recent_wins: number;
}

export interface Analysis {
  team_a: TeamBlock;
  team_b: TeamBlock;
  maps: MapRow[];
  meetings: { date: string; a_won: boolean; maps: { map: string; a: number; b: number }[] }[];
  breakdown: Record<string, number>;
  confidence_notes: string[];
  lineup_source: string;
}

export interface Prediction {
  id: number;
  status: "ok" | "unavailable";
  reason: string | null;
  created_at: string;
  data_as_of: string | null;
  model_version: string;
  trigger: string;
  prob_a?: number;
  prob_b?: number;
  low?: number;
  high?: number;
  pick?: Side;
  category?: string;
  confidence?: Level;
  confidence_score?: number;
  top_factors?: { name: string; favors: Side }[];
  factors?: Factor[];
  analysis?: Analysis;
}

/** Best prices for team A winning, from 0 to 1. */
export interface MarketPrice {
  id: string;
  slug: string;
  bid: number;
  ask: number;
  fee_rate: number;
  liquidity: number;
  as_of: string;
}

export interface Match {
  id: number;
  start: string;
  rescheduled_from: string | null;
  status: "scheduled" | "live" | "finished" | "postponed" | "cancelled" | "unknown";
  event: string | null;
  stage: string | null;
  tier: string | null;
  best_of: number | null;
  team_a: Team;
  team_b: Team;
  score_a: number | null;
  score_b: number | null;
  map_scores: [number, number][] | null;
  winner: Side | null;
  prediction: Prediction | null;
  market: MarketPrice | null;
}

export interface Slate {
  generated_at: string;
  schedule_as_of: string | null;
  history_as_of: string | null;
  model_version: string | null;
  refresh_minutes: number;
  matches: Match[];
}

export interface Snapshot {
  created_at: string;
  status: "ok" | "unavailable";
  prob_a: number | null;
  low: number | null;
  high: number | null;
  confidence: Level | null;
  trigger: string;
  reason: string | null;
  model_version: string;
}

export interface RosterMove {
  date: string;
  in: string[];
  out: string[];
}

export interface MatchDetail extends Match {
  snapshots: Snapshot[];
  roster_changes: Record<Side, RosterMove[]>;
  result: { correct: boolean; log_loss: number; brier: number; settled_at: string } | null;
}

export interface Metrics {
  n: number;
  accuracy?: number;
  log_loss?: number;
  brier?: number;
  auc?: number | null;
  ece?: number;
  mean_confidence?: number;
}

export interface Bin {
  low: number;
  high: number;
  n: number;
  predicted: number;
  actual: number;
  se: number;
}

export interface Delta {
  delta: number;
  low: number;
  high: number;
}

export interface BacktestRow {
  start: string;
  team_a: string;
  team_b: string;
  event: string | null;
  best_of: number;
  prob_a: number;
  winner: 0 | 1;
}

export interface History {
  generated_at: string;
  predictions: (Match & { correct: boolean })[];
  recent_results: Match[];
  backtest: BacktestRow[];
}

export interface Performance {
  generated_at: string;
  live: {
    overall: Metrics;
    last_7_days: Metrics;
    last_30_days: Metrics;
    by_category: (Metrics & { category: string })[];
    calibration: Bin[];
    market: { model: Metrics; market: Metrics; difference: Delta } | null;
    since: string | null;
  };
  backtest: {
    chosen: string;
    rows: { development: number; test: number; final_fit: number };
    windows: { train_from: string; validation_from: string; test_from: string; test_to: string };
    candidates: { model: string; validation: Metrics; vs_elo: Delta; test: Metrics; test_vs_elo: Delta }[];
    test_slices: Record<string, (Metrics & { group: string })[]>;
    test_calibration: Bin[];
    test_categories: (Metrics & { category: string })[];
    ablation: { group: string; log_loss_increase: number }[];
    confidence_levels: (Metrics & { level: Level; mean_range: number })[];
    history_matches: number;
  } | null;
  models: { version: string; algorithm: string; created_at: string; active: boolean; n_train: number; test: Metrics | null; live: Metrics }[];
}

export interface Status {
  generated_at: string;
  healthy: boolean;
  sources: {
    name: string;
    title: string;
    url: string;
    licence: string;
    role: string;
    status: string;
    stale: boolean;
    last_checked_at: string | null;
    last_success_at: string | null;
    data_as_of: string | null;
    version: string | null;
    rows: number | null;
    error: string | null;
  }[];
  jobs: Record<string, { status: string; started_at: string; finished_at: string | null; last_success_at: string | null; error: string | null }>;
  counts: Record<string, number>;
  roster_changes: (RosterMove & { team: string })[];
}

export interface BetRecord {
  rule: string;
  n: number;
  expected: number | null;
  actual: number | null;
  low: number | null;
  high: number | null;
}

export interface MarketRecord {
  generated_at: string;
  live: { matches: number; since: string | null; rows: BetRecord[] };
  backtest: {
    measured_on: string;
    from: string;
    to: string;
    matches: number;
    fee_rate: number;
    half_spread: number;
    model: Metrics;
    market: Metrics;
    rows: BetRecord[];
  } | null;
}
