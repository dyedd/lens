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
import type { FormState, Locale } from "./channelTypes";

export const PROTOCOL_DETECTION_CHUNK_SIZE = 10;

export type ProtocolDetectionProgress = {
  completed: number;
  total: number;
};

export type ProtocolDetectionTarget = {
  configId: string;
  baseUrlId: string;
  baseUrl: string;
  endpointKind: SiteBaseUrlKind;
  modelListUrl: string | null;
  credential: SiteModelTestCredential;
  modelNames: string[];
};

export type ChunkDetectionOutcome = {
  detectedByModel: Map<string, ProtocolKind[]>;
  aborted: boolean;
  unverifiedCount: number;
  firstReason: string;
};

export type ProtocolDetectionToast = {
  kind: "success" | "warning";
  message: string;
  description?: string;
};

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
      if (!selectedKeys.has(aggregateModelGroupKey(model.model_name))) {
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
      // Probe each (base_url, model_name) once even when bound to multiple credentials.
      if (seenModels.has(modelName)) continue;
      seenModels.add(modelName);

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
  chunkSize: number,
  endpointKind: SiteBaseUrlKind,
): ChunkDetectionOutcome {
  const detectedByModel = new Map<string, ProtocolKind[]>();
  let aborted = false;
  let unverifiedCount = 0;
  let firstReason = "";

  for (const item of values) {
    const validProtocols = Array.from(new Set(item.protocols)).filter(
      (protocol) => endpointSupportsProtocol(endpointKind, [protocol]),
    );
    if (item.status === "detected" && validProtocols.length > 0) {
      detectedByModel.set(item.model_name.trim(), validProtocols);
      continue;
    }
    unverifiedCount += 1;
    if (item.status === "aborted") {
      aborted = true;
    }
    const reason = item.reason?.trim();
    if (!firstReason && reason) {
      firstReason = reason;
    }
  }
  unverifiedCount += Math.max(0, chunkSize - values.length);

  return { detectedByModel, aborted, unverifiedCount, firstReason };
}

export function applyDetectedProtocols(
  current: FormState,
  configId: string,
  selectedKeys: ReadonlySet<string>,
  originalProtocols: ReadonlyMap<string, ProtocolKind[]>,
  detectedByModel: ReadonlyMap<string, ProtocolKind[]>,
): FormState {
  const next: FormState = {
    ...current,
    protocolConfigs: current.protocolConfigs.map((config) => {
      if (config.id !== configId) return config;
      return {
        ...config,
        models: config.models.map((model) => {
          if (!selectedKeys.has(aggregateModelGroupKey(model.model_name))) {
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
          return { ...model, protocols };
        }),
      };
    }),
  };
  return { ...next, protocolConfigs: rebuildProtocolConfigs(next) };
}

export function formatProtocolDetectionToast(
  detectedCount: number,
  unverifiedCount: number,
  firstReason: string,
  locale: Locale,
): ProtocolDetectionToast {
  const description = firstReason || undefined;
  if (detectedCount > 0 && unverifiedCount === 0) {
    return {
      kind: "success",
      message:
        locale === "zh-CN"
          ? `已实测并填充 ${detectedCount} 个模型的协议，保存后生效`
          : `Verified and filled protocols for ${detectedCount} models; save to apply`,
    };
  }
  if (detectedCount > 0) {
    return {
      kind: "warning",
      message:
        locale === "zh-CN"
          ? `已实测填充 ${detectedCount} 个模型，${unverifiedCount} 个未确认并保留原配置`
          : `Verified ${detectedCount} models; ${unverifiedCount} unverified kept as-is`,
      description,
    };
  }
  return {
    kind: "warning",
    message:
      locale === "zh-CN"
        ? "未能实测确认所选模型的协议，已保留当前配置"
        : "Could not verify protocols for the selected models; current settings were kept",
    description,
  };
}
