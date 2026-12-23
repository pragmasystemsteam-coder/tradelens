// Response shapes of the customer API (Detailed Design 4.2). Prices are integers in the
// instrument's smallest unit with `price_scale` beside them; times are ISO 8601 UTC.

export type Direction = "bull" | "bear";
export type SetupTimeframe = "15m" | "1h" | "4h";
export type ChartTimeframe = "5m" | "15m" | "1h" | "4h" | "1d";

export interface Entitlements {
  asset_classes: string[];
  mtf_detail: "strip" | "full";
  chart_history_candles: number;
  max_watchlists: number | null;
  max_watchlist_items: number | null;
  custom_settings: boolean;
  [key: string]: unknown;
}

export interface Me {
  user: {
    id: string;
    email: string;
    name: string;
    timezone: string;
    trading_style: "scalping" | "intraday" | "swing";
    billing_country: string | null;
  };
  plan: { code: string; name: string };
  entitlements: Entitlements;
  subscription: { status: string; trial_ends_at: string | null } | null;
  unread_notifications?: number;
}

export interface SetupRow {
  id: string;
  instrument: string;
  display_name: string;
  asset_class: string;
  price_scale: number;
  timeframe: SetupTimeframe;
  profile: string;
  direction: Direction;
  patterns: string[];
  sessions: string[];
  q: number;
  c: number;
  combined: number;
  high_quality: boolean;
  counter_trend: boolean;
  zone: { low: number; high: number };
  zone_state: string;
  invalidation: number;
  spread: number;
  status: string;
  confirm_time: string;
}

export interface SetupsPage {
  items: SetupRow[];
  next_cursor: string | null;
  data_as_of: string | null;
  series_delayed: string[];
}

export interface Factor {
  code: string;
  score: "Q" | "C";
  points: number | null;
  max: number;
  reason: string | null;
  locked: boolean;
}

export interface SetupDetail extends SetupRow {
  factors: Factor[];
  explanation: string;
  opposing_level: number | null;
  origin_time: string;
  rule_version: string;
  scoring_version: string;
  mtf: { timeframe: string; role: string; trend_internal: string | null }[];
  revisions: { at: string; combined: number; status: string; reason: string }[];
}

export interface Candle {
  t: string;
  o: number;
  h: number;
  l: number;
  c: number;
  spread: number;
}

export interface ChartEvent {
  id: string;
  type: string;
  structure: string | null;
  direction: Direction | null;
  level: number | null;
  origin_time: string;
  confirm_time: string;
}

export interface ChartZone {
  id: string;
  kind: "ob" | "fvg";
  direction: Direction;
  low: number;
  high: number;
  state: string;
  state_time?: string;
  origin_time: string;
  confirm_time: string;
}

export interface LiquidityLevel {
  id: string;
  kinds: string[];
  side: "buy" | "sell";
  price: number;
  origin_time: string;
  confirm_time: string;
  status: "active" | "ended";
  end_reason: string | null;
  end_time: string | null;
}

export interface ChartPayload {
  instrument: string;
  timeframe: ChartTimeframe;
  price_scale: number;
  settings: {
    kind: "official" | "preset" | "custom";
    preset: string | null;
    rule_version: string;
    profile_version_id?: string | null;
    profile_name?: string | null;
    profile_version?: number | null;
  };
  status: { state: string; delayed_since: string | null; last_candle_time: string | null };
  candles: Candle[];
  has_more: boolean;
  events: ChartEvent[];
  zones: ChartZone[];
  htf_zones: (ChartZone & { timeframe: string })[];
  liquidity: LiquidityLevel[];
  setups: { id: string; direction: Direction; combined: number; status: string; zone_id: string }[];
  trend_strip: { timeframe: string; internal: string; external: string; as_of: string | null }[];
  provisional: {
    swings: { type: string; structure: string; price: number; origin_time: string }[];
  };
  live_price: { bid: number; ask: number; mid: number; time: string; stale: boolean } | null;
  /** The current, unfinished candle: display only, never used for setups. */
  forming: FormingCandle | null;
}

export interface FormingCandle {
  t: string;
  o: number;
  h: number;
  l: number;
  c: number;
  closes_at: string;
}

export interface Instrument {
  code: string;
  display_name: string;
  asset_class: string;
  price_scale: number;
  available: boolean;
}

export interface Watchlist {
  id: string;
  name: string;
  instruments: string[];
}

export interface WatchlistItem {
  instrument: string;
  display_name: string;
  asset_class: string;
  price_scale: number;
  available: boolean;
  last_price: number | null;
  data_status: string;
  best_setup: {
    id: string;
    timeframe: SetupTimeframe;
    direction: Direction;
    combined: number;
  } | null;
  custom_applied?: boolean;
  custom?: {
    timeframe: string;
    trend: "bull" | "bear" | "neutral";
    last_event: {
      type: string;
      structure: string;
      direction: Direction;
      confirm_time: string;
    } | null;
    active_zones: number;
  } | null;
  /** Day 9: trend and zone status with the official settings (1H). */
  official?: {
    timeframe: string;
    trend: "bull" | "bear" | "neutral";
    active_zones: number;
    zone_state: string | null;
  } | null;
}

/** GET /analysis/{instrument}/{tf} (CR-006). Candidates are display only, never setups. */
export interface AnalysisCandidate {
  kind: "candidate";
  label: string;
  direction: Direction;
  break: { id: string; type: string; level: number | null; confirm_time: string };
  displacement_id: string | null;
  sweep_id: string | null;
  zone: {
    id: string;
    kind: string;
    low: number;
    high: number;
    state: string;
    nearby: boolean;
  } | null;
  checks: { code: "break" | "displacement" | "zone_in_move"; met: boolean }[];
  patterns: string[];
  factors: {
    code: string;
    score: "Q" | "C";
    max: number;
    points: number | null;
    locked: boolean;
  }[];
  q: number;
  c: number | null;
  combined: number;
  counter_trend: boolean;
}

export interface AnalysisPayload {
  instrument: string;
  timeframe: string;
  price_scale: number;
  as_of: string;
  recent_bars: number;
  candidate_bars: number;
  trend_strip: ChartPayload["trend_strip"];
  structure: {
    id: string;
    type: string;
    structure: string | null;
    direction: Direction | null;
    level: number | null;
    origin_time: string;
    confirm_time: string;
  }[];
  zones: {
    id: string;
    kind: string;
    direction: Direction;
    low: number;
    high: number;
    state: string;
    confirm_time: string;
  }[];
  liquidity: { id: string; kinds: string[]; side: string; price: number }[];
  setups: {
    id: string;
    direction: Direction;
    combined: number;
    q: number;
    c: number | null;
    status: string;
    counter_trend: boolean;
    patterns: string[];
    break_event_id: string;
    confirm_time: string;
  }[];
  pattern_counts: Record<string, number>;
  candidates: AnalysisCandidate[];
}

/** What the chart shows when patterns are chosen in the scanner (CR-006). */
export interface PatternFilter {
  patterns: string[];
  match: "any" | "all";
  others: "fade" | "hide";
}

// ---------------------------------------------------------------- alerts (task 3.7)
export type AlertTemplate =
  | "setup_confirmed"
  | "enter_ob"
  | "enter_fvg"
  | "mitigation_50"
  | "setup_invalidated"
  | "score_threshold";

export interface AlertRule {
  id: string;
  template: AlertTemplate;
  instruments: string[];
  timeframe: SetupTimeframe;
  direction: Direction | null;
  min_score: number;
  cooldown_minutes: number;
  paused: boolean;
  inactive_reason: string | null;
  profile_version_id: string | null;
  profile: { id: string; name: string; version: number } | null;
  suspended_instruments: string[];
  created_at: string;
}

export interface AlertList {
  items: AlertRule[];
  limits: { max_alert_rules: number; active: number };
}

export interface AlertHistoryItem {
  id: number;
  sent_at: string;
  channel: "in_app" | "email";
  status: string;
  reason: string | null;
  rule: { id: string | null; template: AlertTemplate; timeframe: string; deleted: boolean };
  event: {
    type: string;
    instrument: string;
    timeframe: string;
    direction: Direction | null;
    summary: string;
    setup_id: string | null;
  };
}

export interface NotificationItem {
  id: number;
  title: string;
  body: string;
  link: string | null;
  created_at: string;
  read: boolean;
}

export interface NotificationPage {
  items: NotificationItem[];
  unread_count: number;
  next_cursor: string | null;
}

// ---------------------------------------------------------------- custom settings (task 3.7)
export type SettingValue = string | number | null;
export type UserSettings = Record<string, SettingValue>;

export interface PresetsPayload {
  rule_version: string;
  presets: { code: string; name: string; settings: UserSettings }[];
  schema: Record<string, { allowed: SettingValue[]; mode: "basic" | "advanced" }>;
}

export interface ProfileVersion {
  id: string;
  version: number;
  settings: UserSettings;
  settings_hash: string;
  created_at: string;
  linked_alerts?: number;
}

export interface ProfileSummary {
  id: string;
  name: string;
  created_at: string;
  latest_version: ProfileVersion;
}

export interface ProfileList {
  items: ProfileSummary[];
  limits: { max_profiles: number; used: number };
}

export interface ProfileDetail {
  id: string;
  name: string;
  created_at: string;
  versions: ProfileVersion[];
}

/** A setup that played out or aged out in the last 3 days (`GET /setups/ended`, Day 9). */
export interface EndedSetup {
  id: string;
  instrument: string;
  display_name: string;
  asset_class: string;
  timeframe: SetupTimeframe;
  direction: Direction;
  combined: number;
  status: "target_reached" | "aged_out";
  ended_at: string;
  confirm_time: string;
}
