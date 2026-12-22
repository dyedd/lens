import type { ProtocolKind } from "@/lib/api/protocols";
import type {
  SiteBaseUrlKind,
  SiteModelProtocolDetectionPayload,
  SiteModelProtocolDetectionResult,
  SiteModelTestCredential,
} from "@/lib/api/sites";
import { fallbackCredentialName } from "@/lib/credentialLabels";
import { paramOverrideDraftToRules } from "@/lib/upstreamRules";
import { paramDraftsFromJson } from "./channelAdvancedJson";
import { formHeaders } from "./channelForm";
import {
  endpointSupportsProtocol,
  rebuildProtocolConfigs,
} from "./channelFormConversion";
import {
  aggregateModelGroupKey,
  protocolConfigModelKey,
} from "./channelModels";
import type {
  FormModel,
  FormProtocolConfig,
  FormState,
  Locale,
  ProtocolSource,
} from "./channelTypes";

export const PROTOCOL_DETECTION_CHUNK_SIZE = 10;

export type ProtocolDetectionProgress = {
  completed: number;
  total: number;
};

type ProtocolDetectionTarget = {
  configId: string;
  baseUrlId: string;
  baseUrl: string;
  endpointKind: SiteBaseUrlKind;
  modelListUrl: string | null;
  credential: SiteModelTestCredential;
  modelNames: string[];
};

type ChunkDetectionOutcome = {
  detectedByModel: Map<string, ProtocolKind[]>;
  aborted: boolean;
  firstReason: string;
};

type ProtocolDetectionToast = {
  kind: "success" | "warning";
  message: string;
  description?: string;
};

function isSelected(
  selected: ReadonlySet<string>,
  config: FormProtocolConfig,
  model: FormModel,
) {
  return (
    selected.has(aggregateModelGroupKey(model.model_name)) ||
    selected.has(protocolConfigModelKey(config, model))
  );
}

export function buildProtocolDetectionTargets(
  form: FormState,
  selectedKeys: ReadonlySet<string>,
): { hasSelectedModel: boolean; targets: ProtocolDetectionTarget[] } {
  let hasSelectedModel = false;
  const credentialsById = new Map(
    form.credentials.map(
      (credential, index) => [credential.id, { credential, index }] as const,
    ),
  );
  const targets: ProtocolDetectionTarget[] = [];

  for (const config of form.protocolConfigs) {
    const boundAddress = form.base_urls.find(
      (url) => url.id === config.base_url_id,
    );
    const baseUrl = boundAddress?.url.trim() ?? "";
    const endpointKind = boundAddress?.kind ?? "default";
    const seenModels = new Set<string>();
    const targetByCredential = new Map<string, ProtocolDetectionTarget>();

    for (const model of config.models) {
      if (!isSelected(selectedKeys, config, model)) {
        continue;
      }
      hasSelectedModel = true;
      const modelName = model.model_name.trim();
      if (!baseUrl || endpointKind === "models" || !modelName) continue;
      const entry = credentialsById.get(model.credential_id);
      if (!entry?.credential.api_key.trim()) continue;
      if (
        entry.credential.base_url_ids !== null &&
        !entry.credential.base_url_ids.includes(config.base_url_id)
      ) {
        continue;
      }
      if (selectedKeys.has(aggregateModelGroupKey(model.model_name))) {
        if (seenModels.has(modelName)) continue;
        seenModels.add(modelName);
      }

      let target = targetByCredential.get(entry.credential.id);
      if (!target) {
        const modelListAddress = form.base_urls.find(
          (url) =>
            url.kind === "models" &&
            url.url.trim() &&
            (entry.credential.base_url_ids === null ||
              entry.credential.base_url_ids.includes(url.id)),
        );
        target = {
          configId: config.id,
          baseUrlId: config.base_url_id,
          baseUrl,
          endpointKind,
          modelListUrl: modelListAddress?.url.trim() || null,
          credential: {
            id: entry.credential.id,
            name:
              entry.credential.name.trim() ||
              fallbackCredentialName(entry.index),
            api_key: entry.credential.api_key.trim(),
            base_url_ids: entry.credential.base_url_ids,
          },
          modelNames: [],
        };
        targetByCredential.set(entry.credential.id, target);
        targets.push(target);
      }
      target.modelNames.push(modelName);
    }
  }

  return { hasSelectedModel, targets };
}

export function createProtocolDetectionPayloadBuilder(form: FormState) {
  const headers = formHeaders(form);
  const paramOverride = paramOverrideDraftToRules(
    paramDraftsFromJson(form.paramsJson) ?? [],
  );
  const channelProxy = form.channel_proxy.trim();

  return (
    target: ProtocolDetectionTarget,
    modelNames: string[],
  ): SiteModelProtocolDetectionPayload => ({
    supports_model_listing: form.supports_model_listing,
    base_url_id: target.baseUrlId,
    base_url: target.baseUrl,
    endpoint_kind: target.endpointKind,
    ...(target.modelListUrl ? { model_list_url: target.modelListUrl } : {}),
    headers,
    proxy_mode: form.proxy_mode,
    channel_proxy: channelProxy,
    param_override: paramOverride,
    credential: target.credential,
    model_names: modelNames,
  });
}

export function captureOriginalModelProtocols(
  form: Pick<FormState, "protocolConfigs">,
): Map<string, ProtocolKind[]> {
  return new Map(
    form.protocolConfigs.flatMap((config) =>
      config.models.map(
        (model) =>
          [protocolConfigModelKey(config, model), model.protocols] as const,
      ),
    ),
  );
}

export function parseProtocolDetectionChunk(
  values: SiteModelProtocolDetectionResult[],
  modelNames: string[],
  endpointKind: SiteBaseUrlKind,
): ChunkDetectionOutcome {
  const detectedByModel = new Map<string, ProtocolKind[]>();
  let aborted = false;
  let firstReason = "";

  for (const item of values) {
    const modelName = item.model_name.trim();
    if (!modelNames.includes(modelName)) continue;
    const validProtocols = Array.from(new Set(item.protocols)).filter(
      (protocol) => endpointSupportsProtocol(endpointKind, [protocol]),
    );
    if (item.status === "detected" && validProtocols.length > 0) {
      detectedByModel.set(modelName, validProtocols);
      continue;
    }
    if (item.status === "aborted") {
      aborted = true;
    }
    const reason = item.reason?.trim();
    if (!firstReason && reason) {
      firstReason = reason;
    }
  }
  return { detectedByModel, aborted, firstReason };
}

export function applyDetectedProtocols(
  current: FormState,
  target: ProtocolDetectionTarget,
  selectedKeys: ReadonlySet<string>,
  originalProtocols: ReadonlyMap<string, ProtocolKind[]>,
  detectedByModel: ReadonlyMap<string, ProtocolKind[]>,
): FormState {
  const next: FormState = {
    ...current,
    protocolConfigs: current.protocolConfigs.map((config) => {
      if (config.id !== target.configId) return config;
      return {
        ...config,
        models: config.models.map((model) => {
          if (
            !selectedKeys.has(aggregateModelGroupKey(model.model_name)) &&
            (model.credential_id !== target.credential.id ||
              !selectedKeys.has(protocolConfigModelKey(config, model)))
          ) {
            return model;
          }
          const original = originalProtocols.get(
            protocolConfigModelKey(config, model),
          );
          const protocols = detectedByModel.get(model.model_name.trim());
          if (
            !original ||
            !protocols ||
            model.protocols.length !== original.length ||
            model.protocols.some((protocol) => !original.includes(protocol))
          ) {
            return model;
          }
          const source: ProtocolSource = ![
            "default",
            "china",
            "protocol",
          ].includes(target.endpointKind)
            ? "endpoint"
            : protocols.some((protocol) =>
                  [
                    "openai_embedding",
                    "openai_image",
                    "rerank",
                    "jev",
                  ].includes(protocol),
                )
              ? "specialized"
              : "probe";
          return { ...model, protocols, protocolSource: source };
        }),
      };
    }),
  };
  return { ...next, protocolConfigs: rebuildProtocolConfigs(next) };
}

export function formatProtocolDetectionToast(
  detectedCount: number,
  total: number,
  firstReason: string,
  locale: Locale,
): ProtocolDetectionToast {
  const description = firstReason || undefined;
  const progress = `${detectedCount}/${total}`;
  if (detectedCount === total) {
    return {
      kind: "success",
      message:
        locale === "zh-CN"
          ? `已识别协议 ${progress}，保存后生效`
          : `Protocols detected (${progress}). Save to apply.`,
    };
  }
  if (detectedCount > 0) {
    return {
      kind: "warning",
      message:
        locale === "zh-CN"
          ? `已识别协议 ${progress}，其余保留原配置`
          : `Protocols detected (${progress}). Other settings kept.`,
      description,
    };
  }
  return {
    kind: "warning",
    message:
      locale === "zh-CN"
        ? "未识别出协议，已保留原配置"
        : "Could not detect protocols. Current settings kept.",
    description,
  };
}
