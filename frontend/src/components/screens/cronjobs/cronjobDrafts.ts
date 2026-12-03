import type { CronjobItem, CronjobScheduleType } from "@/lib/api/cronjobs";
import type { SettingItem } from "@/lib/api/settings";

export type TaskDraft = {
  enabled: boolean;
  scheduleType: CronjobScheduleType;
  intervalHours: string;
  runAtHour: string;
  runAtMinute: string;
  weekdays: string[];
};

export type RetentionDraft = {
  enabled: boolean;
  period: string;
};

export const REQUEST_LOG_PRUNE_TASK_ID = "request_log_prune";
export const REQUEST_LOG_STATS_PERSIST_TASK_ID = "request_log_stats_persist";
export const RELAY_LOG_KEEP_ENABLED = "relay_log_keep_enabled";
export const RELAY_LOG_KEEP_PERIOD = "relay_log_keep_period";

export function intervalHours(draft: TaskDraft) {
  return Number(draft.intervalHours);
}

export function sortedWeekdays(values: string[]) {
  return [...new Set(values)].sort(
    (left, right) => Number(left) - Number(right),
  );
}

function splitRunAtTime(value: string | null | undefined) {
  const [hour = "03", minute = "00"] = (value || "03:00").split(":", 2);
  return {
    runAtHour: hour.padStart(2, "0").slice(0, 2),
    runAtMinute: minute.padStart(2, "0").slice(0, 2),
  };
}

export function runAtTime(draft: TaskDraft) {
  return `${draft.runAtHour}:${draft.runAtMinute}`;
}

export function taskDraft(item: CronjobItem): TaskDraft {
  const runAt = splitRunAtTime(item.run_at_time);
  return {
    enabled: item.enabled,
    scheduleType: item.schedule_type,
    intervalHours: String(Math.max(item.interval_hours, 1)),
    runAtHour: runAt.runAtHour,
    runAtMinute: runAt.runAtMinute,
    weekdays: sortedWeekdays(item.weekdays.map(String)),
  };
}

export function parseRetentionSettings(
  items: SettingItem[] | undefined,
): RetentionDraft {
  const mapping = new Map((items ?? []).map((item) => [item.key, item.value]));
  return {
    enabled: !["0", "false", "no", "off"].includes(
      (mapping.get(RELAY_LOG_KEEP_ENABLED) ?? "true").toLowerCase(),
    ),
    period: mapping.get(RELAY_LOG_KEEP_PERIOD) ?? "7",
  };
}

export function coerceRetentionDays(value: string) {
  const days = Number(value);
  return Number.isInteger(days) && days >= 1 && days <= 36_500
    ? String(days)
    : "7";
}

export function isRetentionDraftInvalid(draft: RetentionDraft) {
  if (!draft.enabled) return false;
  const days = Number(draft.period);
  return !Number.isInteger(days) || days < 1 || days > 36_500;
}

export function isDraftInvalid(draft: TaskDraft) {
  const intervalNumber = Number(draft.intervalHours);
  if (!Number.isInteger(intervalNumber) || intervalNumber < 1) return true;
  if (
    draft.scheduleType !== "interval" &&
    (!draft.runAtHour || !draft.runAtMinute)
  ) {
    return true;
  }
  return draft.scheduleType === "weekly" && draft.weekdays.length === 0;
}
