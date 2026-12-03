import type { HeaderRule } from "@/lib/upstreamRules";
import { headerDraftToRules } from "@/lib/upstreamRules";
import { headerDraftsFromJson } from "./channelAdvancedJson";
import { protocolConfigEffectiveProtocols } from "./channelModels";
import type {
  FormCredential,
  FormProtocolConfig,
  FormState,
} from "./channelTypes";

export function activeBaseUrlValue(
  form: Pick<FormState, "base_urls">,
  protocolConfig: Pick<FormProtocolConfig, "base_url_id">,
) {
  const boundBaseUrl = protocolConfig.base_url_id
    ? form.base_urls.find((item) => item.id === protocolConfig.base_url_id)
    : undefined;
  if (boundBaseUrl?.url.trim()) return boundBaseUrl.url;
  return (
    form.base_urls.find((item) => item.url.trim())?.url ||
    form.base_urls[0]?.url ||
    ""
  );
}

export function formHeaders(
  form: Pick<FormState, "headersJson">,
): HeaderRule[] {
  return headerDraftToRules(headerDraftsFromJson(form.headersJson) ?? []);
}

export function canonicalizeCredentialIds(values: string[]) {
  return Array.from(new Set(values.map((item) => item.trim()).filter(Boolean)));
}

export function protocolConfigSelectedCredentialIds(
  protocolConfig: Pick<FormProtocolConfig, "credential_ids">,
) {
  return canonicalizeCredentialIds(protocolConfig.credential_ids);
}

export function activeSelectedCredentialIds(
  form: FormState,
  config: FormProtocolConfig,
) {
  const credentials = new Map(
    form.credentials.map((credential) => [credential.id, credential]),
  );
  return protocolConfigSelectedCredentialIds(config).filter((id) => {
    const credential = credentials.get(id);
    return Boolean(credential?.api_key.trim());
  });
}

export function createLocalId(prefix: string) {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function emptyCredential(): FormCredential {
  return {
    id: createLocalId("credential"),
    name: "",
    api_key: "",
    rate_source: "none",
    rate_protocol_config_id: "",
    rate_group: "",
    rate_multiplier: null,
    rate_observed_at: null,
    rate_last_synced_at: null,
    rate_last_error: "",
    base_url_ids: null,
  };
}

function parseApiKeyLines(value: string) {
  const keys: string[] = [];
  for (const line of value.split(/\r?\n/)) {
    const apiKey = line.trim();
    if (apiKey && !keys.includes(apiKey)) keys.push(apiKey);
  }
  return keys;
}

/** 批量添加密钥时保留已有 Key 的身份和配置。 */
function appendApiKeyLines(credentials: FormCredential[], lines: string) {
  const existing = new Set(credentials.map((item) => item.api_key.trim()));
  const added: FormCredential[] = [];
  for (const apiKey of parseApiKeyLines(lines)) {
    if (existing.has(apiKey)) continue;
    existing.add(apiKey);
    added.push({
      ...emptyCredential(),
      id: `pending-${createLocalId("credential")}`,
      api_key: apiKey,
    });
  }
  return added.length ? [...credentials, ...added] : credentials;
}

export function addApiKeyDraft(form: FormState): {
  form: FormState;
  added: number;
} {
  const lines = form.newApiKeysLines;
  const keys = parseApiKeyLines(lines);
  if (!keys.length) return { form, added: 0 };
  const credentials = appendApiKeyLines(form.credentials, lines);
  return {
    form: { ...form, newApiKeysLines: "", credentials },
    added: credentials.length - form.credentials.length,
  };
}

export function acceptApiKeyDrafts(form: FormState): FormState {
  return addApiKeyDraft(form).form;
}

/** Includes draft lines that have not been moved into the key list yet. */
export function applyApiKeyDrafts(form: FormState): FormState {
  const accepted = acceptApiKeyDrafts(form);
  if (accepted.credentials === form.credentials) return form;
  return { ...form, credentials: accepted.credentials };
}

function isPendingCredentialId(id: string) {
  return id.startsWith("pending-");
}

/** Drops the editor-only pending marker so saved keys keep a plain ID. */
export function persistedCredentialId(id: string) {
  return isPendingCredentialId(id) ? id.slice("pending-".length) : id;
}

export const emptyProtocolConfig = (
  baseUrlId = "",
  credentialIds: string[] = [],
): FormProtocolConfig => ({
  id: createLocalId("protocol"),
  base_url_id: baseUrlId,
  credential_ids: [...credentialIds],
  protocols: [],
  models: [],
});

export const emptyForm = (): FormState => {
  const baseUrlId = createLocalId("baseurl");
  return {
    name: "",
    tags: [],
    newApiKeysLines: "",
    base_urls: [
      {
        id: baseUrlId,
        url: "",
        kind: "default",
      },
    ],
    credentials: [],
    protocolConfigs: [emptyProtocolConfig(baseUrlId)],
    proxy_mode: "inherit",
    supports_model_listing: true,
    channel_proxy: "",
    headersJson: "",
    paramsJson: "",
  };
};

export function invalidProtocolBaseUrlCount(form: FormState) {
  const baseUrlIds = new Set(
    form.base_urls.filter((item) => item.url.trim()).map((item) => item.id),
  );
  return form.protocolConfigs.filter(
    (item) =>
      protocolConfigEffectiveProtocols(item).length > 0 &&
      !baseUrlIds.has(item.base_url_id),
  ).length;
}

export function invalidModelProtocolCount(form: FormState) {
  return form.protocolConfigs.reduce((total, protocolConfig) => {
    return (
      total +
      protocolConfig.models.filter((model) => model.protocols.length === 0)
        .length
    );
  }, 0);
}
