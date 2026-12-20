import type { HealthTier } from "@/lib/api/sites";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

export const SEARCH_DEBOUNCE_MS = 300;

export type HealthMode = "model" | "channel";
export type HealthHours = "1" | "6" | "24";

export type { Locale };

export const HEALTH_HOURS = [
  { value: "1", zh: "1 小时", en: "1 hour" },
  { value: "6", zh: "6 小时", en: "6 hours" },
  { value: "24", zh: "24 小时", en: "24 hours" },
] as const;

const TIER_LABELS: Record<HealthTier, [string, string]> = {
  "no-data": ["暂无数据", "No data"],
  healthy: ["运行正常", "Healthy"],
  "mostly-healthy": ["少量失败", "Few failures"],
  partial: ["偶尔失败", "Occasional failures"],
  major: ["较多失败", "Many failures"],
  "all-failed": ["全部失败", "All failed"],
};

const BUCKET_TONE: Record<HealthTier, string> = {
  "no-data": "bg-muted",
  "all-failed": "bg-primary/15",
  major: "bg-primary/30",
  partial: "bg-primary/45",
  "mostly-healthy": "bg-primary/70",
  healthy: "bg-primary",
};

export function healthTierLabel(tier: HealthTier, locale: Locale) {
  return titleForLocale(locale, ...TIER_LABELS[tier]);
}

export function bucketTone(tier: HealthTier) {
  return BUCKET_TONE[tier];
}

export function formatSuccessRate(successCount: number, totalCount: number) {
  if (!totalCount) return "-";
  return `${((successCount / totalCount) * 100).toFixed(2)}%`;
}
