// M9 R3/R4 (docs/loop/m9-plan.md): German display names, greeting, relative time, plan day labels.
// Raw values below were taken from server/app (identifiers only, no data):
//   health-check kinds: server/app/tools/health_check.py (Literal kind)
//   insight kinds:      server/app/analytics/rules.py (RULES)
//   tools:              server/app/tools/*.py (Tool name=...)
//   jobs:               server/app/agent/jobs.py (JOB_*), notify/dispatch.py (JOB), api/routes_export.py
//   actions:            agent/jobs.py (Outcome actions, QUIET_ACTIONS), notify/dispatch.py, routes_export.py
//   reasons:            agent/jobs.py ({"reason": ...} details of skipped/waiting outcomes)
// Expected times are Europe/Berlin semantics like web/src/format.ts. The process runs in a
// non-Berlin zone on purpose: the labels must not depend on the device time zone.
process.env.TZ = "America/New_York";

import { describe, expect, it } from "vitest";
import {
  actionLabel,
  greeting,
  healthCheckLabel,
  insightLabel,
  jobLabel,
  logReason,
  planDayLabel,
  reasonLabel,
  relativeTime,
  shortDayLabel,
  toolLabel,
} from "./labels";

const HEALTH_CHECK_KINDS = ["breathing_1min", "outdoor_run_vo2", "checkin"];
const INSIGHT_KINDS = [
  "hrv_streak",
  "sleep_debt",
  "heavy_week",
  "missing_checkin",
  "missing_measurement",
];
const TOOLS = [
  "get_overview",
  "get_days",
  "get_trend",
  "get_patterns",
  "get_calendar",
  "get_checkins",
  "get_plan",
  "save_plan",
  "request_health_check",
  "remember",
];
const JOBS = [
  "morning_briefing",
  "rules_hourly",
  "insight_followup",
  "weekly_review",
  "expire_checks",
  "backup",
  "caldav_sync",
  "purge_raw",
  "notify",
  "api",
  "mcp",
];
const ACTIONS = [
  "done",
  "skipped",
  "error",
  "sent",
  "suppressed_quiet",
  "delete_all_data",
  "waiting",
  "already_done",
  "noop",
];

const REASONS = [
  "too_early",
  "no_sleep_data",
  "error_cooldown",
  "no_key",
  "chat_reserve",
  "busy",
  "limit",
  "quiet_hours",
  "not_sqlite_file",
];

const UNKNOWN = ["foo_bar_baz", "brand_new_kind_2", "x"];

function expectDisplay(label: string, raw: string): void {
  expect(typeof label).toBe("string");
  expect(label.trim().length, `empty label for ${raw}`).toBeGreaterThan(0);
  expect(label, `label for ${raw} contains "_"`).not.toContain("_");
  if (raw.includes("_")) expect(label).not.toBe(raw);
}

const CATEGORIES: [string, (v: string) => string, string[]][] = [
  ["healthCheckLabel", healthCheckLabel, HEALTH_CHECK_KINDS],
  ["insightLabel", insightLabel, INSIGHT_KINDS],
  ["toolLabel", toolLabel, TOOLS],
  ["jobLabel", jobLabel, JOBS],
  ["actionLabel", actionLabel, ACTIONS],
  ["reasonLabel", reasonLabel, REASONS],
];

describe("R3 display names", () => {
  for (const [name, fn, values] of CATEGORIES) {
    describe(name, () => {
      for (const v of values) {
        it(`maps ${v} to a German label`, () => expectDisplay(fn(v), v));
      }
      it("gives distinct labels for distinct known values", () => {
        const labels = values.map(fn);
        expect(new Set(labels).size).toBe(values.length);
      });
      for (const v of UNKNOWN) {
        it(`falls back neutrally for unknown ${v}`, () => expectDisplay(fn(v), v));
      }
    });
  }
});

// Berlin wall clock -> Date. Winter: CET = UTC+1, summer: CEST = UTC+2.
const winter = (hhmm: string, day = "2026-12-04") => new Date(`${day}T${hhmm}:00+01:00`);
const summer = (hhmm: string, day = "2026-07-01") => new Date(`${day}T${hhmm}:00+02:00`);

describe("R4 greeting by Berlin time of day", () => {
  it.each([
    ["06:00", "Guten Morgen"],
    ["10:59", "Guten Morgen"],
    ["11:00", "Guten Tag"],
    ["17:59", "Guten Tag"],
    ["18:00", "Guten Abend"],
  ])("winter %s -> %s", (t, want) => {
    expect(greeting(winter(t))).toBe(want);
  });
  it.each([
    ["06:00", "Guten Morgen"],
    ["10:59", "Guten Morgen"],
    ["11:00", "Guten Tag"],
    ["17:59", "Guten Tag"],
    ["18:00", "Guten Abend"],
  ])("summer time (CEST) %s -> %s", (t, want) => {
    expect(greeting(summer(t))).toBe(want);
  });
});

describe("timezone independence", () => {
  it("runs under a non-Berlin device time zone", () => {
    expect(new Date("2026-12-04T12:00:00Z").getTimezoneOffset()).toBe(300); // New York, EST
  });
});

describe("R6 agent log reason", () => {
  it("maps a JSON reason to a German label without underscores", () => {
    const l = logReason('{"reason":"chat_reserve"}');
    expect(l).toBe("Anfragen für den Chat reserviert");
    expect(l).not.toContain("_");
  });
  it("unknown reason falls back neutrally", () => {
    expect(logReason('{"reason":"new_thing"}')).toBe("New thing");
  });
  it("other keys, non-JSON and empty detail show nothing", () => {
    expect(logReason('{"items":3,"job_id":"x_y"}')).toBe("");
    expect(logReason("plain text_detail")).toBe("");
    expect(logReason("{broken")).toBe("");
    expect(logReason(null)).toBe("");
    expect(logReason('{"reason":5}')).toBe("");
  });
});

describe("R4 relativeTime", () => {
  const now = winter("15:00"); // Fr 2026-12-04 15:00 Berlin = 14:00Z
  const ago = (ms: number) => new Date(now.getTime() - ms).toISOString();
  const MIN = 60_000;

  it("under one minute -> gerade eben", () => {
    expect(relativeTime(now.toISOString(), now)).toBe("gerade eben");
    expect(relativeTime(ago(59_000), now)).toBe("gerade eben");
  });
  it("any future time -> gerade eben", () => {
    expect(relativeTime(ago(-30_000), now)).toBe("gerade eben");
    expect(relativeTime(ago(-5 * MIN), now)).toBe("gerade eben");
    expect(relativeTime(ago(-3 * 60 * MIN), now)).toBe("gerade eben");
    expect(relativeTime(ago(-3 * 24 * 60 * MIN), now)).toBe("gerade eben");
  });
  it("minutes -> vor N Min", () => {
    expect(relativeTime(ago(12 * MIN), now)).toBe("vor 12 Min");
  });
  it("hours -> vor N h", () => {
    expect(relativeTime(ago(3 * 60 * MIN), now)).toBe("vor 3 h");
  });
  it("accepts UTC timestamps with Z (storage format)", () => {
    expect(relativeTime("2026-12-04T13:48:00Z", now)).toBe("vor 12 Min");
  });
  it("previous Berlin calendar day -> gestern", () => {
    expect(relativeTime("2026-12-03T19:00:00Z", now)).toBe("gestern"); // Do 20:00 Berlin
  });
  it("uses the Berlin day boundary, not UTC", () => {
    // 2026-12-02T23:30Z is Do 3.12. 00:30 in Berlin -> yesterday relative to Fr 4.12. 09:00.
    expect(relativeTime("2026-12-02T23:30:00Z", winter("09:00"))).toBe("gestern");
  });
  it("older -> short date D.M.", () => {
    expect(relativeTime("2026-12-04T10:00:00Z", winter("12:00", "2026-12-06"))).toBe("4.12.");
    expect(relativeTime("2026-11-20T10:00:00Z", now)).toBe("20.11.");
  });
  it("older date uses the Berlin calendar day", () => {
    // 2026-12-01T23:30Z = Mi 2.12. 00:30 Berlin.
    expect(relativeTime("2026-12-01T23:30:00Z", now)).toBe("2.12.");
  });
});

describe("R4 planDayLabel", () => {
  it("today -> Heute · Fr 4.12.", () => {
    expect(planDayLabel("2026-12-04", "2026-12-04")).toBe("Heute · Fr 4.12.");
  });
  it("tomorrow -> Morgen · Sa 5.12.", () => {
    expect(planDayLabel("2026-12-05", "2026-12-04")).toBe("Morgen · Sa 5.12.");
  });
  it("other day -> full weekday + D.M.", () => {
    expect(planDayLabel("2026-12-06", "2026-12-04")).toBe("Sonntag 6.12.");
    expect(planDayLabel("2026-12-03", "2026-12-04")).toBe("Donnerstag 3.12.");
  });
  it("tomorrow across a year boundary", () => {
    expect(planDayLabel("2027-01-01", "2026-12-31")).toBe("Morgen · Fr 1.1.");
  });
  it("tomorrow across the DST switch (29.3.2026)", () => {
    expect(planDayLabel("2026-03-29", "2026-03-28")).toBe("Morgen · So 29.3.");
    expect(planDayLabel("2026-03-30", "2026-03-28")).toBe("Montag 30.3.");
  });
});

describe("shortDayLabel", () => {
  it("weekday + D.M.", () => {
    expect(shortDayLabel("2026-12-21")).toBe("Mo 21.12.");
    expect(shortDayLabel("2026-03-29")).toBe("So 29.3.");
  });
  it("invalid input is returned unchanged", () => {
    expect(shortDayLabel("bad")).toBe("bad");
  });
});
