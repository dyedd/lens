import type {
  RequestLogFilterOption,
  RequestLogItem,
} from "@/lib/api/requests";
import type { SettingItem } from "@/lib/api/settings";
import { formatCredentialDisplayName } from "@/lib/credentialLabels";
import { type Locale, titleForLocale } from "@/lib/I18nContext";
import {
  TIME_RANGE_OPTIONS,
  type TimeRange,
} from "../overview/overviewMetrics";

export const PAGE_SIZE_OPTIONS = [25, 50, 100] as const;
export const REQUEST_LOG_DETAIL_GC_TIME = 60_000;
export const RELAY_LOG_BODY_ENABLED = "relay_log_body_enabled";
export const EMPTY_FILTER_OPTION_ID = "n/a";

export type StatusFilter =
  | "all"
  | "running"
  | "success"
  | "failed"
  | "cancelled";
export type SortMode = "latest" | "cost" | "latency" | "tokens";
export type PrivacyFilter =
  | "all"
  | "handled"
  | "masked"
  | "warned"
  | "blocked"
  | "failed_masked";
export type RequestLogAgent = "codex" | "claude_code" | "other" | "unknown";

export function privacyActionLabel(
  action: RequestLogItem["privacy_action"],
  locale: Locale,
) {
  switch (action) {
    case "mask":
      return titleForLocale(locale, "已脱敏", "Masked");
    case "warn":
      return titleForLocale(locale, "仅告警", "Warned");
    case "block":
      return titleForLocale(locale, "拦截策略命中", "Block rule matched");
    default:
      return titleForLocale(locale, "命中", "Matched");
  }
}

export function privacyOutcomeLabel(
  item: Pick<
    RequestLogItem,
    "privacy_status" | "privacy_action" | "privacy_count"
  >,
  locale: Locale,
) {
  if (item.privacy_status === "blocked")
    return titleForLocale(locale, "已拦截", "Blocked");
  if (item.privacy_status === "detection_error")
    return titleForLocale(locale, "隐私检测失败", "Privacy detection failed");
  if (item.privacy_status === "history_error")
    return titleForLocale(
      locale,
      "隐私历史校验失败",
      "Privacy history check failed",
    );
  if (item.privacy_status === "restoration_error")
    return titleForLocale(
      locale,
      "响应内容还原失败",
      "Response restoration failed",
    );
  if (item.privacy_status === "disabled")
    return titleForLocale(locale, "规则未启用", "Rules disabled");
  if (item.privacy_count > 0)
    return privacyActionLabel(item.privacy_action, locale);
  if (item.privacy_status === "checked")
    return titleForLocale(locale, "无命中", "No matches");
  return titleForLocale(locale, "无处理记录", "No privacy record");
}

export function isPrivacyFilter(value: string): value is PrivacyFilter {
  return (
    value === "all" ||
    value === "handled" ||
    value === "masked" ||
    value === "warned" ||
    value === "blocked" ||
    value === "failed_masked"
  );
}

export function isTimeRange(value: string | null): value is TimeRange {
  return TIME_RANGE_OPTIONS.some((option) => option.value === value);
}

export function isRequestLogAgent(
  value: string | null,
): value is RequestLogAgent {
  return (
    value === "codex" ||
    value === "claude_code" ||
    value === "other" ||
    value === "unknown"
  );
}

/** Read whether relay body logging is enabled from settings. */
export function parseRelayLogBodyEnabled(settings: SettingItem[] | undefined) {
  const item = settings?.find(
    (setting) => setting.key === RELAY_LOG_BODY_ENABLED,
  );
  return item?.value.trim().toLowerCase() === "true";
}

/** Format a millisecond duration for display. */
export function formatMs(value: number | null | undefined) {
  if (value === null || value === undefined) return "-";
  if (value < 1000) return `${value} ms`;
  return `${(value / 1000).toFixed(2)} s`;
}

export function formatOutputTps(
  item: Pick<
    RequestLogItem,
    | "billing_mode"
    | "lifecycle_status"
    | "is_stream"
    | "first_token_latency_ms"
    | "output_tokens"
  >,
  elapsedMs: number,
) {
  if (
    item.billing_mode === "non_tokens" ||
    item.lifecycle_status === "connecting" ||
    item.lifecycle_status === "streaming" ||
    item.output_tokens <= 0 ||
    (item.is_stream && item.first_token_latency_ms <= 0)
  ) {
    return "-";
  }
  const outputMs = item.is_stream
    ? elapsedMs - item.first_token_latency_ms
    : elapsedMs;
  return outputMs > 0
    ? `${((item.output_tokens * 1000) / outputMs).toFixed(1)} tok/s`
    : "-";
}

export function formatMoney(value: number | null | undefined) {
  return `$${(value ?? 0).toFixed(6)}`;
}

/** Format a monetary value or a pending placeholder. */
export function formatMaybeMoney(
  value: number | null | undefined,
  pending: boolean,
) {
  if (pending && !value) return "-";
  return formatMoney(value);
}

export function formatCount(value: number) {
  return value.toLocaleString();
}

/** Format a count or a pending placeholder. */
export function formatMaybeCount(value: number, pending: boolean) {
  if (pending && !value) return "-";
  return formatCount(value);
}

/** Format cache reads as a share of input_tokens, which includes cache tokens. */
export function formatCacheHitRate(
  item: Pick<RequestLogItem, "input_tokens" | "cache_read_input_tokens">,
) {
  if (!item.input_tokens) return "-";
  return `${Math.round((item.cache_read_input_tokens / item.input_tokens) * 100)}%`;
}

export function shortenGatewayKeyId(value?: string | null) {
  if (!value) return "";
  if (value.length <= 10) return value;
  return `${value.slice(0, 4)}...${value.slice(-4)}`;
}

/** Format the gateway API key label for a request log. */
export function formatGatewayKeyLabel(
  item: Pick<RequestLogItem, "gateway_key_id" | "gateway_key_remark">,
  locale: "zh-CN" | "en-US",
) {
  return (
    item.gateway_key_remark?.trim() ||
    shortenGatewayKeyId(item.gateway_key_id) ||
    titleForLocale(locale, "未绑定网关密钥", "No gateway key")
  );
}

export function formatInternalCredentialLabel(
  item: Pick<
    RequestLogItem,
    "credential_id" | "credential_name" | "credential_number"
  >,
  locale: "zh-CN" | "en-US",
) {
  const credentialName = item.credential_name?.trim();
  if (item.credential_number > 0 || credentialName) {
    return formatCredentialDisplayName(
      credentialName,
      item.credential_number,
      locale,
    );
  }
  return credentialName || shortenGatewayKeyId(item.credential_id);
}

/** Format a channel credential label for a request log. */
export function formatChannelCredentialLabel(
  item: Pick<
    RequestLogItem,
    | "channel_id"
    | "channel_name"
    | "credential_id"
    | "credential_name"
    | "credential_number"
    | "channel_has_multiple_credentials"
  >,
  locale: "zh-CN" | "en-US",
) {
  const channelLabel =
    item.channel_name ||
    item.channel_id ||
    titleForLocale(locale, "未选择渠道", "No channel");
  if (!item.channel_has_multiple_credentials) return channelLabel;
  const credentialLabel = formatInternalCredentialLabel(item, locale);
  return credentialLabel
    ? `${channelLabel} | ${credentialLabel}`
    : channelLabel;
}

/** Format a localized channel filter option label. */
export function channelFilterOptionLabel(
  item: RequestLogFilterOption,
  locale: "zh-CN" | "en-US",
) {
  if (item.id === EMPTY_FILTER_OPTION_ID) {
    return titleForLocale(locale, "未选择渠道", "No channel");
  }
  return item.label.trim() || item.id;
}

/** Format a localized gateway key filter option label. */
export function gatewayKeyFilterOptionLabel(
  item: RequestLogFilterOption,
  locale: "zh-CN" | "en-US",
) {
  if (item.id === EMPTY_FILTER_OPTION_ID) {
    return titleForLocale(locale, "未绑定网关密钥", "No gateway key");
  }
  const label = item.label.trim();
  return label && label !== item.id ? label : shortenGatewayKeyId(item.id);
}

/** Preserve a selected filter identifier when it is absent from options. */
export function filterOptionsWithSelected(
  items: RequestLogFilterOption[] | undefined,
  selectedId: string | null,
) {
  const options = items ?? [];
  if (!selectedId || options.some((item) => item.id === selectedId)) {
    return options;
  }
  return [{ id: selectedId, label: selectedId }, ...options];
}

/** Resolve the model name displayed for a request. */
export function getRequestModelDisplayName(
  item: Pick<
    RequestLogItem,
    "requested_group_name" | "resolved_group_name" | "upstream_model_name"
  >,
) {
  return (
    item.resolved_group_name ||
    item.requested_group_name ||
    item.upstream_model_name ||
    "n/a"
  );
}

export function getDistinctUpstreamModelName(
  item: Pick<
    RequestLogItem,
    "requested_group_name" | "resolved_group_name" | "upstream_model_name"
  >,
) {
  const primary = getRequestModelDisplayName(item).trim();
  const upstream = item.upstream_model_name?.trim();
  return upstream && upstream !== primary ? upstream : null;
}

export type JsonValue =
  | null
  | boolean
  | number
  | string
  | JsonValue[]
  | { [key: string]: JsonValue };

/** Parse a JSON value and return null when parsing fails. */
export function tryParseJsonValue(value: string) {
  try {
    return JSON.parse(value) as JsonValue;
  } catch {
    return null;
  }
}

export function formatHtmlErrorContent(value: string) {
  return value
    .replace(/>\s*</g, ">\n<")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(
      /<\/(p|div|section|article|header|footer|main|h1|h2|h3|h4|h5|h6|li|ul|ol|pre|code)>/gi,
      "$&\n",
    )
    .trim();
}

/** Extract the first string value of common error shapes, or null. */
function knownErrorMessage(value: JsonValue): string | null {
  if (typeof value === "string") return value;
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const container =
    typeof value.error === "object" &&
    value.error !== null &&
    !Array.isArray(value.error)
      ? value.error
      : value;
  for (const key of ["message", "msg", "detail", "error"]) {
    const candidate = container[key];
    if (typeof candidate === "string" && candidate.trim()) {
      return candidate.trim();
    }
  }
  return null;
}

/** Parse a payload as JSON, tolerating a text prefix before the object. */
function parseErrorJson(raw: string): JsonValue | null {
  const direct = tryParseJsonValue(raw);
  if (direct !== null) return direct;
  const jsonStart = raw.indexOf("{");
  if (jsonStart > 0) return tryParseJsonValue(raw.slice(jsonStart));
  return null;
}

/** Collapse a JSON or text error into a single display line. */
export function formatErrorSummary(value: string | null | undefined) {
  const raw = value?.trim();
  if (!raw) return null;
  const parsed = parseErrorJson(raw);
  const known = knownErrorMessage(parsed);
  if (known) return known;
  const display = formatErrorDisplayValue(raw, parsed);
  if (!display) return null;
  if (!display.includes("\n")) return display;
  return (
    display
      .split("\n")
      .map((line) => line.trim())
      .find(Boolean) || display
  );
}

/** Format JSON, HTML, or text errors for readable display. */
export function formatErrorDisplay(value: string | null | undefined) {
  const raw = value?.trim();
  if (!raw) return null;
  return formatErrorDisplayValue(raw, parseErrorJson(raw));
}

function formatErrorDisplayValue(raw: string, parsed: JsonValue | null) {
  if (parsed !== null) return JSON.stringify(parsed, null, 2);
  if (/<!doctype html|<html|<head|<body|<title/i.test(raw)) {
    return formatHtmlErrorContent(raw);
  }
  return raw;
}
