import type {
  CalEvent,
  ChatMessage,
  HealthCheck,
  MemoryItem,
  Metric,
  Overview,
  PlanItem,
  PushSubscriptionIn,
  PushTestResult,
  QuietHours,
  Settings,
  Status,
  Trend,
  Workout,
  LoadEffect,
} from "./types";

/** Header required by the API for every non-GET request with cookie auth (CSRF guard). */
export const CSRF_HEADER = { "X-Requested-With": "baseline" } as const;

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

/** Registers the callback fired on any 401 (except the login request itself). */
export function setUnauthorizedHandler(fn: UnauthorizedHandler | null): void {
  onUnauthorized = fn;
}

export function detailOf(data: unknown, status: number): string {
  if (typeof data === "object" && data !== null && "detail" in data) {
    const d = (data as { detail: unknown }).detail;
    if (typeof d === "string" && d) return d;
  }
  return `HTTP ${status}`;
}

async function readJson(res: Response): Promise<unknown> {
  try {
    return await res.json();
  } catch {
    return undefined;
  }
}

export function requestInit(method: string, body?: unknown, signal?: AbortSignal): RequestInit {
  const headers: Record<string, string> = {};
  if (method !== "GET") Object.assign(headers, CSRF_HEADER);
  const init: RequestInit = { method, headers, credentials: "same-origin" };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  if (signal) init.signal = signal;
  return init;
}

export function handleUnauthorized(status: number, path: string): void {
  if (status === 401 && path !== "/api/login") onUnauthorized?.();
}

export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, requestInit(method, body));
  if (!res.ok) {
    handleUnauthorized(res.status, path);
    throw new ApiError(res.status, detailOf(await readJson(res), res.status));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const qs = (p: Record<string, string | number | undefined>): string => {
  const e = Object.entries(p).filter(([, v]) => v !== undefined);
  return e.length ? "?" + new URLSearchParams(e.map(([k, v]) => [k, String(v)])).toString() : "";
};

export const api = {
  login: (password: string) => request<void>("POST", "/api/login", { password }),
  logout: () => request<void>("POST", "/api/logout"),
  session: () => request<{ authenticated: boolean }>("GET", "/api/session"),
  overview: () => request<Overview>("GET", "/api/overview"),
  checkin: (c: { stress: number; energy: number; mood?: number; note?: string }) =>
    request<unknown>("POST", "/api/checkins", c),
  brief: () => request<{ text: string; created_at: string }>("POST", "/api/brief"),
  performed: (id: number) => request<HealthCheck>("POST", `/api/health-checks/${id}/performed`),
  trend: (metric: Metric, days: number) =>
    request<Trend>("GET", "/api/trend" + qs({ metric, days })),
  patterns: () => request<{ load_effect: LoadEffect | null }>("GET", "/api/patterns"),
  workouts: (days: number) => request<Workout[]>("GET", "/api/workouts" + qs({ days })),
  calendar: (days: number) =>
    request<{ date: string; events: CalEvent[] }[]>("GET", "/api/calendar" + qs({ days })),
  plan: () => request<PlanItem[]>("GET", "/api/plan"),
  setPlanDone: (id: number, done: boolean) =>
    request<PlanItem>("PATCH", `/api/plan/${id}`, { done }),
  deletePlan: (id: number) => request<void>("DELETE", `/api/plan/${id}`),
  settings: () => request<Settings>("GET", "/api/settings"),
  putSettings: (s: Partial<Pick<Settings, "share_daily_data" | "goal" | "demo_measure">> & { quiet_hours?: QuietHours }) =>
    request<Settings>("PUT", "/api/settings", s),
  memory: () => request<MemoryItem[]>("GET", "/api/memory"),
  putMemory: (key: string, value: string) =>
    request<unknown>("PUT", `/api/memory/${encodeURIComponent(key)}`, { value }),
  deleteMemory: (key: string) =>
    request<void>("DELETE", `/api/memory/${encodeURIComponent(key)}`),
  status: () => request<Status>("GET", "/api/status"),
  deleteAllData: () =>
    request<{ deleted: Record<string, number>; kept: string[] }>("DELETE", "/api/data", {
      confirm: "DELETE ALL DATA",
    }),
  chatHistory: () => request<ChatMessage[]>("GET", "/api/chat"),
  clearChat: () => request<void>("DELETE", "/api/chat"),
  pushKey: () => request<{ key: string }>("GET", "/api/push/public-key"),
  pushSubscribe: (s: PushSubscriptionIn) => request<void>("POST", "/api/push/subscribe", s),
  pushTest: () => request<PushTestResult>("POST", "/api/push/test"),
  pushUnsubscribe: (endpoint: string) =>
    request<void>("DELETE", "/api/push/subscribe", { endpoint }),
};
