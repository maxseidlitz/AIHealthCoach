// Response shapes of the Baseline API. Contract: docs/loop/m5-plan.md ("API-Vertrag").
// Dates are YYYY-MM-DD (Europe/Berlin), timestamps ISO-8601 UTC.

export type ReadinessLabel = "good" | "limited" | "low";

export interface LoadEffect {
  mean_hrv_high: number | null;
  mean_hrv_normal: number | null;
  diff: number | null;
  n_high: number;
  n_normal: number;
}

export interface CalEvent {
  start: string;
  start_local: string;
  minutes: number;
  title: string;
  all_day: boolean;
}

export interface Insight {
  id: number;
  kind: string;
  severity: string;
  title: string;
  body: string;
  created_at: string;
}

export interface HealthCheck {
  id: number;
  kind: string;
  due_at: string | null;
  reason: string | null;
  status: "open" | "done" | "expired";
  performed_at: string | null;
  result: { hrv_ms: number; delta_ms: number | null } | null;
}

export interface Overview {
  date: string;
  data_state: "empty" | "ok";
  readiness: number | null;
  readiness_label: ReadinessLabel | null;
  hrv_ms: number | null;
  hrv_latest_ms: number | null;
  hrv_baseline: number | null;
  rhr: number | null;
  rhr_baseline: number | null;
  sleep_h: number | null;
  sleep_baseline_h: number | null;
  meetings: number | null;
  cal_h: number | null;
  work_h: number | null;
  hrv_streak: number;
  sleep_debt_h: number | null;
  preview: { hours: number; events: number } | null;
  load_effect: LoadEffect | null;
  checkin: { stress: number | null; energy: number | null; mood: number | null } | null;
  goal: string | null;
  events_today: CalEvent[];
  insights: Insight[];
  health_checks: HealthCheck[];
  brief: { text: string; created_at: string } | null;
}

export type Metric = "hrv" | "sleep" | "rhr" | "cal" | "steps" | "stress";

export interface TrendPoint {
  date: string;
  value: number | null;
}

export interface Trend {
  metric: Metric;
  unit: string;
  points: TrendPoint[];
  avg: number | null;
  min: number | null;
  max: number | null;
  baseline: number | null;
}

export interface Workout {
  date: string;
  type: string;
  minutes: number;
  start: string;
}

export interface PlanItem {
  id: number;
  date: string;
  time: string;
  title: string;
  minutes: number;
  type: "Training" | "Wellness";
  note: string | null;
  done: boolean;
  created_by: string;
}

export interface QuietHours {
  start: string; // "HH:MM"
  end: string; // "HH:MM"
}

export interface PushTestResult {
  sent_webpush: number;
  sent_ntfy: number;
  suppressed_quiet: boolean;
}

export interface Settings {
  quiet_hours?: QuietHours;
  share_daily_data: boolean;
  goal: string;
  demo_measure: boolean;
  llm_daily_limit: number;
  llm_calls_today: number;
}

export interface MemoryItem {
  key: string;
  value: string;
}

export interface SourceStatus {
  id: "hae" | "calendar" | "checkins" | "mcp";
  label: string;
  last_at: string | null;
  count: number;
}

export interface AgentLogEntry {
  at: string;
  job: string;
  action: string;
  detail: string | null;
}

export interface Status {
  sources: SourceStatus[];
  agent_log: AgentLogEntry[];
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  created_at?: string;
}

export interface PushSubscriptionIn {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}
