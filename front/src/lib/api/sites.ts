import type { HeaderRule, ParamOverrideRule } from "@/lib/upstreamRules";
import { isRecord } from "../typeGuards";
import { ApiError, apiRequest } from "./client";
import type { ModelGroupReconcileReport, ModelTestMode } from "./groups";
import type { ProtocolKind } from "./protocols";

export type { ModelTestMode } from "./groups";

export type ChannelProxyMode = "inherit" | "direct" | "custom";
export type SiteBaseUrlKind =
  | "default"
  | "openai_chat"
  | "openai_responses"
  | "openai_embedding"
  | "openai_image"
  | "anthropic"
  | "gemini"
  | "jev"
  | "rerank"
  | "models"
  | "protocol"
  | "china";
export type SiteBaseUrl = {
  id: string;
  url: string;
  sort_order: number;
  kind: SiteBaseUrlKind;
};
export type SiteBaseUrlInput = {
  id?: string | null;
  url: string;
  kind?: SiteBaseUrlKind;
};
export type SiteCredential = {
  id: string;
  name: string;
  api_key: string;
  sort_order: number;
  base_url_ids: string[] | null;
  rate_source: "none" | "sub2api" | "newapi";
  rate_protocol_config_id: string;
  rate_group: string;
  rate_multiplier: number | null;
  rate_observed_at: string | null;
  rate_last_synced_at: string | null;
  rate_last_error: string;
};
export type SiteCredentialInput = {
  id?: string | null;
  name: string;
  api_key: string;
  base_url_ids: string[] | null;
  rate_source: "none" | "sub2api" | "newapi";
  rate_protocol_config_id: string;
  rate_group: string;
};
export type SiteModel = {
  id: string;
  protocol?: ProtocolKind | null;
  credential_id: string;
  credential_name: string;
  model_name: string;
  enabled: boolean;
  sort_order: number;
  /** Admin override; null falls back to the upstream-reported value. */
  context_window: number | null;
  /** Context window the upstream model list reports. */
  upstream_context_window: number | null;
};
export type SiteModelInput = {
  id?: string | null;
  protocol?: ProtocolKind;
  credential_id: string;
  model_name: string;
  enabled: boolean;
  context_window: number | null;
  upstream_context_window: number | null;
};
export type SiteProtocolConfig = {
  id: string;
  base_url_id: string;
  protocols: ProtocolKind[];
  credential_ids: string[];
  models: SiteModel[];
};
export type SiteProtocolConfigInput = {
  id?: string | null;
  base_url_id: string;
  protocols: ProtocolKind[];
  models: SiteModelInput[];
};
export type Site = {
  id: string;
  name: string;
  enabled: boolean;
  supports_model_listing: boolean;
  tags: string[];
  updated_at?: string | null;
  proxy_mode: ChannelProxyMode;
  channel_proxy: string;
  headers: HeaderRule[];
  param_override: ParamOverrideRule[];
  base_urls: SiteBaseUrl[];
  credentials: SiteCredential[];
  protocols: SiteProtocolConfig[];
};
export type HealthTier =
  | "no-data"
  | "healthy"
  | "mostly-healthy"
  | "partial"
  | "major"
  | "all-failed";
export type HealthBucket = {
  started_at: string;
  ended_at: string;
  success_count: number;
  total_count: number;
  tier: HealthTier;
};
export type HealthItem = {
  id: string;
  name: string;
  cooldown_remaining_seconds: number;
  success_count: number;
  total_count: number;
  tier: HealthTier;
  buckets: HealthBucket[];
};
export type HealthSummary = {
  started_at: string;
  ended_at: string;
  items: HealthItem[];
  next_offset: number | null;
};
export type SitePayload = {
  name: string;
  supports_model_listing: boolean;
  tags: string[];
  proxy_mode: ChannelProxyMode;
  channel_proxy: string;
  headers: HeaderRule[];
  param_override: ParamOverrideRule[];
  base_urls: SiteBaseUrlInput[];
  credentials: SiteCredentialInput[];
  protocols: SiteProtocolConfigInput[];
};
export type ChannelModelSyncResultItem = {
  site_id: string;
  site_name: string;
  protocol_config_id: string;
  credential_id: string;
  credential_name: string;
  status: "updated" | "unchanged" | "failed";
  error: string;
  missing: string[];
};
export type ChannelModelSyncPayload = {
  site_ids?: string[] | null;
  credential_ids?: string[] | null;
};

/** One model sync run: per-key catalog changes, then where models ended up. */
export type ChannelModelSyncResponse = {
  /** Empty when nothing was synced and the run was not recorded. */
  id: string;
  started_at: string | null;
  finished_at: string | null;
  items: ChannelModelSyncResultItem[];
  groups: ModelGroupReconcileReport;
};
export type SiteBatchImportBaseUrlInput = {
  ref: string;
  url: string;
  kind?: SiteBaseUrlKind;
};
export type SiteBatchImportCredentialInput = {
  ref: string;
  name?: string;
  api_key: string;
  base_url_refs: string[] | null;
};
export type SiteBatchImportModelInput = {
  model_name: string;
  credential_ref: string;
  enabled?: boolean;
};
export type SiteBatchImportProtocolInput = {
  protocol?: ProtocolKind;
  base_url_ref: string;
  credential_refs: string[];
  models?: SiteBatchImportModelInput[];
};
export type SiteBatchImportItem = {
  name: string;
  enabled: boolean;
  supports_model_listing?: boolean;
  tags: string[];
  proxy_mode?: ChannelProxyMode;
  channel_proxy?: string;
  headers?: HeaderRule[];
  param_override?: ParamOverrideRule[];
  base_urls: SiteBatchImportBaseUrlInput[];
  credentials: SiteBatchImportCredentialInput[];
  protocols: SiteBatchImportProtocolInput[];
};
export type SiteBatchImportPayload = { sites: SiteBatchImportItem[] };
export type SiteBatchImportFieldError = {
  field: string;
  message: string;
};
export type SiteBatchImportItemResult = {
  index: number;
  name: string;
  status: "created" | "skipped" | "error" | "not_committed";
  reason: string;
  errors: SiteBatchImportFieldError[];
};
export type SiteBatchImportResult = {
  committed: boolean;
  created_count: number;
  skipped_count: number;
  error_count: number;
  not_committed_count: number;
  items: SiteBatchImportItemResult[];
};
export type SiteEndpointProbePayload = {
  base_url: string;
  proxy_mode: ChannelProxyMode;
  channel_proxy: string;
};
/** Round-trip time until the endpoint answers with response headers. */
export type SiteEndpointProbeResult = {
  success: boolean;
  status_code: number | null;
  latency_ms: number;
  error_message: string;
};
export type SiteModelFetchPayload = {
  supports_model_listing?: boolean;
  base_url_id: string;
  base_url: string;
  endpoint_kind?: SiteBaseUrlKind;
  /** Picks the list endpoint and auth headers; omitted, each one is tried. */
  protocol?: ProtocolKind;
  model_pattern?: string;
  headers: HeaderRule[];
  proxy_mode: ChannelProxyMode;
  channel_proxy: string;
  credentials: {
    id?: string | null;
    name: string;
    api_key: string;
    base_url_ids: string[] | null;
  }[];
  credential_ids: string[];
};
export type SiteModelFetchItem = {
  protocol_source: "endpoint" | "catalog" | "name" | "default";
  credential_id: string;
  credential_name: string;
  model_name: string;
  protocol: ProtocolKind;
  context_window: number | null;
};
export type ProtocolDetectionStatus = "detected" | "inconclusive" | "aborted";
export type SiteModelTestCredential = {
  id: string;
  name: string;
  api_key: string;
  base_url_ids: string[] | null;
};
export type SiteModelProtocolDetectionPayload = {
  supports_model_listing: boolean;
  base_url_id: string;
  base_url: string;
  endpoint_kind: SiteBaseUrlKind;
  model_list_url?: string | null;
  headers: HeaderRule[];
  proxy_mode: ChannelProxyMode;
  channel_proxy: string;
  param_override: ParamOverrideRule[];
  credential: SiteModelTestCredential;
  model_names: string[];
};
export type SiteModelProtocolDetectionResult = {
  model_name: string;
  protocols: ProtocolKind[];
  status: ProtocolDetectionStatus;
  reason: string;
};
export type SiteModelTestPayload = {
  protocol: ProtocolKind;
  base_url_id: string;
  base_url: string;
  headers: HeaderRule[];
  proxy_mode: ChannelProxyMode;
  channel_proxy: string;
  param_override: ParamOverrideRule[];
  credential: SiteModelTestCredential;
  model_name: string;
  test_mode: ModelTestMode;
};
export type SiteModelTestResult = {
  success: boolean;
  status_code: number | null;
  latency_ms: number;
  model_name: string;
  credential_id: string;
  output_text: string;
  error_message: string;
  debug?: {
    request: {
      method: string;
      path: string;
      headers: Record<string, string>;
      body: unknown;
    };
    response: {
      headers: Record<string, string>;
      body: string;
    };
  } | null;
};

export function syncChannelModels(
  payload: ChannelModelSyncPayload = {},
): Promise<ChannelModelSyncResponse> {
  return apiRequest<ChannelModelSyncResponse>("/admin/channel-model-sync", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function importSites<T>(payload: {
  sites: T[];
}): Promise<SiteBatchImportResult> {
  const value = await apiRequest<unknown>("/admin/sites/import", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  if (!isSiteBatchImportResult(value, payload.sites.length)) {
    throw new ApiError("Invalid channel import response from API", 200);
  }
  return value;
}

function isSiteBatchImportResult(
  value: unknown,
  expectedItems: number,
): value is SiteBatchImportResult {
  if (
    !isRecord(value) ||
    !Array.isArray(value.items) ||
    value.items.length !== expectedItems
  ) {
    return false;
  }
  const counts = { created: 0, skipped: 0, error: 0, not_committed: 0 };
  for (const [index, item] of value.items.entries()) {
    if (
      !isRecord(item) ||
      item.index !== index ||
      typeof item.name !== "string" ||
      typeof item.reason !== "string" ||
      !Array.isArray(item.errors) ||
      !item.errors.every(
        (error) =>
          isRecord(error) &&
          typeof error.field === "string" &&
          typeof error.message === "string",
      ) ||
      (item.status !== "created" &&
        item.status !== "skipped" &&
        item.status !== "error" &&
        item.status !== "not_committed")
    ) {
      return false;
    }
    counts[item.status]++;
  }
  return (
    value.committed === counts.created > 0 &&
    value.created_count === counts.created &&
    value.skipped_count === counts.skipped &&
    value.error_count === counts.error &&
    value.not_committed_count === counts.not_committed
  );
}
