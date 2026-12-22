import { type Locale, titleForLocale } from "@/lib/I18nContext";
import { isRecord } from "@/lib/typeGuards";
import {
  EMPTY_HEADER_RULE,
  EMPTY_PARAM_OVERRIDE_RULE,
  type HeaderRuleDraft,
  headerDraftToRules,
  headerRulesToDraft,
  isHeaderRule,
  isParamOverrideRule,
  paramOverrideDraftToRules,
  paramOverrideRulesToDraft,
  type UpstreamHeadersDraft,
  type UpstreamParamOverrideDraft,
} from "@/lib/upstreamRules";

/** Parse a JSON object, returning null for invalid or non-object values. */
export function parseJsonObject(
  rawValue: string,
): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(rawValue.trim());
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

type HeaderItem = HeaderRuleDraft;

const EMPTY_HEADERS: HeaderItem[] = [EMPTY_HEADER_RULE];

function parseHeaderRows(value: unknown): HeaderItem[] {
  if (!Array.isArray(value)) return [...EMPTY_HEADERS];
  return headerRulesToDraft(value.filter(isHeaderRule));
}

function hasHeaderValueWithoutKey(headers: HeaderItem[]) {
  return headers.some((header) => header.value.trim() && !header.key.trim());
}

export function createEmptyUpstreamHeadersDraft(): UpstreamHeadersDraft {
  return { rules: [...EMPTY_HEADERS] };
}

export function parseUpstreamHeadersConfig(
  rawValue: string | undefined,
): UpstreamHeadersDraft {
  if (!rawValue?.trim()) return createEmptyUpstreamHeadersDraft();
  const payload = parseJsonObject(rawValue);
  return {
    rules: parseHeaderRows(payload?.rules),
  };
}

export function serializeUpstreamHeadersConfig(config: UpstreamHeadersDraft) {
  return JSON.stringify({ rules: headerDraftToRules(config.rules) });
}

export function validateUpstreamHeadersConfig(
  config: UpstreamHeadersDraft,
  locale: Locale,
) {
  if (hasHeaderValueWithoutKey(config.rules)) {
    return titleForLocale(
      locale,
      "请求头名称不能为空。",
      "Header names are required.",
    );
  }
  return null;
}

export function createEmptyUpstreamParamOverrideDraft(): UpstreamParamOverrideDraft {
  return { rules: [{ ...EMPTY_PARAM_OVERRIDE_RULE }] };
}

export function parseUpstreamParamOverrideConfig(
  rawValue: string | undefined,
): UpstreamParamOverrideDraft {
  const payload = rawValue?.trim() ? parseJsonObject(rawValue) : null;
  return {
    rules: Array.isArray(payload?.rules)
      ? paramOverrideRulesToDraft(payload.rules.filter(isParamOverrideRule))
      : [{ ...EMPTY_PARAM_OVERRIDE_RULE }],
  };
}

export function serializeUpstreamParamOverrideConfig(
  config: UpstreamParamOverrideDraft,
) {
  return JSON.stringify({ rules: paramOverrideDraftToRules(config.rules) });
}

export function validateUpstreamParamOverrideConfig(
  config: UpstreamParamOverrideDraft,
  locale: Locale,
) {
  for (const rule of config.rules) {
    const path = rule.path.trim();
    if (!path) continue;
    if (path === "model" || path.startsWith("model.")) {
      return titleForLocale(
        locale,
        "参数规则不可覆盖 model。",
        "Parameter rules cannot override model.",
      );
    }
    if (rule.action === "set" && !rule.value.trim()) {
      return titleForLocale(
        locale,
        "参数值不能为空。",
        "Parameter values are required.",
      );
    }
  }
  return null;
}
