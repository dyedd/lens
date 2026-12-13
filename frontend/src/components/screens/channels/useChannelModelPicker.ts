import {
  type Dispatch,
  type SetStateAction,
  useEffect,
  useRef,
  useState,
} from "react";
import { toast } from "sonner";
import { apiRequest, getApiErrorMessage } from "@/lib/api/client";
import type {
  SiteModelFetchItem,
  SiteModelFetchPayload,
  SiteModelProtocolDetectionResult,
} from "@/lib/api/sites";
import {
  credentialLabel,
  fallbackCredentialName,
  formatCredentialTitle,
} from "@/lib/credentialLabels";
import { acceptApiKeyDrafts, formHeaders } from "./channelForm";
import {
  endpointSupportsProtocol,
  rebuildProtocolConfigs,
} from "./channelFormConversion";
import { modelSourceKey, protocolConfigModelKey } from "./channelModels";
import {
  applyDetectedProtocols,
  buildProtocolDetectionTargets,
  captureOriginalModelProtocols,
  createProtocolDetectionPayloadBuilder,
  formatProtocolDetectionToast,
  PROTOCOL_DETECTION_CHUNK_SIZE,
  type ProtocolDetectionProgress,
  parseProtocolDetectionChunk,
} from "./channelProtocolDetection";
import type { FormState, Locale, PickerModelItem } from "./channelTypes";

export type RemoteModelItem = PickerModelItem & {
  credentialName: string;
  credentialTitle: string;
  baseUrl: string;
};

export type RemoteModelCatalog = {
  items: RemoteModelItem[];
  boundSources: Set<string>;
  credentialCount: number;
};

const CONTEXT_DETECTION_CHUNK_SIZE = 1000;

type CredentialModelRule = { credentialId: string; pattern: string };

export function useChannelModelPicker({
  form,
  setForm,
  sessionKey,
  locale,
}: {
  form: FormState;
  setForm: Dispatch<SetStateAction<FormState>>;
  sessionKey: string | null;
  locale: Locale;
}) {
  const [fetching, setFetching] = useState(false);
  const catalogSignal = useRef<AbortSignal | null>(null);
  const [detectingContext, setDetectingContext] = useState(false);
  const [detectionProgress, setDetectionProgress] =
    useState<ProtocolDetectionProgress | null>(null);
  const contextController = useRef<AbortController | null>(null);
  const protocolController = useRef<AbortController | null>(null);
  const detecting = detectingContext || detectionProgress !== null;

  useEffect(() => {
    if (sessionKey === null) return;
    return () => {
      contextController.current?.abort();
      contextController.current = null;
      setDetectingContext(false);
      protocolController.current?.abort();
      protocolController.current = null;
      setDetectionProgress(null);
    };
  }, [sessionKey]);

  function cancelProtocolDetection() {
    protocolController.current?.abort();
    protocolController.current = null;
    setDetectionProgress(null);
  }

  /** Fetches every base URL with each of its keys; failures only warn. */
  async function discoverRemoteCatalog(
    signal: AbortSignal,
    rule?: CredentialModelRule,
  ): Promise<RemoteModelCatalog | null> {
    if (signal.aborted) return null;
    if (!form.supports_model_listing && !rule) return null;
    const drafted = acceptApiKeyDrafts(form);
    const editor = {
      ...drafted,
      protocolConfigs: rebuildProtocolConfigs(drafted),
    };
    setForm(editor);
    const headers = formHeaders(editor);
    const targetsBySource = new Map<
      string,
      {
        configs: typeof editor.protocolConfigs;
        payload: SiteModelFetchPayload;
      }
    >();
    for (const config of editor.protocolConfigs) {
      const address = editor.base_urls.find(
        (url) => url.id === config.base_url_id,
      );
      if (!address) continue;
      for (const credentialId of config.credential_ids) {
        if (rule && credentialId !== rule.credentialId) continue;
        const index = editor.credentials.findIndex(
          (item) => item.id === credentialId,
        );
        const credential = editor.credentials[index];
        const source =
          editor.base_urls.find(
            (url) =>
              url.kind === "models" &&
              url.url.trim() &&
              (credential.base_url_ids === null ||
                credential.base_url_ids.includes(url.id)),
          ) ?? address;
        const key = JSON.stringify([source.id, credentialId]);
        const existing = targetsBySource.get(key);
        if (existing) {
          existing.configs.push(config);
          continue;
        }
        targetsBySource.set(key, {
          configs: [config],
          payload: {
            supports_model_listing: editor.supports_model_listing,
            base_url_id: source.id,
            base_url: source.url.trim(),
            endpoint_kind: source.kind,
            ...(rule ? { model_pattern: rule.pattern } : {}),
            headers,
            proxy_mode: editor.proxy_mode,
            channel_proxy: editor.channel_proxy.trim(),
            credentials: [
              {
                id: credential.id,
                name: credential.name.trim() || fallbackCredentialName(index),
                api_key: credential.api_key.trim(),
                base_url_ids: credential.base_url_ids,
              },
            ],
            credential_ids: [credential.id],
          },
        });
      }
    }
    const targets = [...targetsBySource.values()];
    if (!targets.length) {
      toast.error(
        locale === "zh-CN"
          ? "请先填写渠道地址和 API Key"
          : "Enter a channel URL and API key first",
      );
      return null;
    }
    catalogSignal.current = signal;
    setFetching(true);
    try {
      const results = await Promise.allSettled(
        targets.map((target) =>
          apiRequest<SiteModelFetchItem[]>("/admin/site-model-discoveries", {
            method: "POST",
            body: JSON.stringify(target.payload),
            signal,
          }),
        ),
      );
      if (signal.aborted) return null;
      const credentialIndexById = new Map(
        editor.credentials.map((item, index) => [item.id, index] as const),
      );
      const items: RemoteModelItem[] = results.flatMap((result, index) =>
        result.status === "fulfilled"
          ? result.value.flatMap((item) => {
              const credentialIndex = credentialIndexById.get(
                item.credential_id,
              );
              if (credentialIndex === undefined) return [];
              const credential = editor.credentials[credentialIndex];
              return targets[index].configs.flatMap((config) => {
                const address = editor.base_urls.find(
                  (url) => url.id === config.base_url_id,
                );
                if (!address) return [];
                const existing = config.models.find(
                  (model) =>
                    model.credential_id === item.credential_id &&
                    model.model_name === item.model_name,
                );
                const candidateProtocols = existing?.protocols.length
                  ? existing.protocols
                  : [item.protocol];
                const protocols = candidateProtocols.filter((protocol) =>
                  endpointSupportsProtocol(address.kind, [protocol]),
                );
                return protocols.map((protocol) => ({
                  ...item,
                  protocol,
                  protocol_config_id: config.id,
                  credentialName: credentialLabel(
                    credential,
                    credentialIndex,
                    locale,
                  ),
                  credentialTitle: formatCredentialTitle(
                    credential,
                    credentialIndex,
                    locale,
                  ),
                  baseUrl: address.url,
                }));
              });
            })
          : [],
      );
      const failure = results.find((result) => result.status === "rejected");
      if (failure) {
        const message = getApiErrorMessage(
          failure.reason,
          locale === "zh-CN" ? "获取模型失败" : "Failed to fetch models",
        );
        if (rule || !items.length) {
          toast.error(message);
          return null;
        }
        toast.warning(
          locale === "zh-CN"
            ? "部分地址获取失败，已显示其余结果"
            : "Some URLs failed; showing the rest",
          { description: message },
        );
      }
      return {
        items: [
          ...new Map(
            items.map((item) => [modelSourceKey(item), item]),
          ).values(),
        ],
        boundSources: new Set(
          editor.protocolConfigs.flatMap((config) =>
            config.models.flatMap((model) =>
              model.protocols.map((protocol) =>
                modelSourceKey({
                  ...model,
                  protocol_config_id: config.id,
                  protocol,
                }),
              ),
            ),
          ),
        ),
        credentialCount: new Set(
          targets.flatMap((target) => target.payload.credential_ids),
        ).size,
      };
    } finally {
      if (catalogSignal.current === signal) {
        catalogSignal.current = null;
        setFetching(false);
      }
    }
  }

  function importRemoteModels(items: PickerModelItem[]) {
    if (
      contextController.current ||
      protocolController.current ||
      !items.length
    )
      return;
    items = [
      ...new Map(items.map((item) => [modelSourceKey(item), item])).values(),
    ];
    const existingSources = new Set(
      form.protocolConfigs.flatMap((config) =>
        config.models.map((model) => protocolConfigModelKey(config, model)),
      ),
    );
    const newModels = items.filter(
      (item) =>
        !existingSources.has(
          protocolConfigModelKey({ id: item.protocol_config_id }, item),
        ),
    );
    const addedSources = new Set(
      newModels.map((item) =>
        protocolConfigModelKey({ id: item.protocol_config_id }, item),
      ),
    );
    setForm((current) => {
      const configs = rebuildProtocolConfigs(current);
      const enabledByCredential = new Map<string, Map<string, boolean>>();
      for (const { models } of configs) {
        for (const model of models) {
          let enabledByModel = enabledByCredential.get(model.credential_id);
          if (!enabledByModel) {
            enabledByModel = new Map();
            enabledByCredential.set(model.credential_id, enabledByModel);
          }
          if (!enabledByModel.has(model.model_name)) {
            enabledByModel.set(model.model_name, model.enabled);
          }
        }
      }
      const next = {
        ...current,
        protocolConfigs: configs.map((config) => {
          const models = [...config.models];
          for (const item of items) {
            if (
              item.protocol_config_id !== config.id ||
              !config.credential_ids.includes(item.credential_id)
            )
              continue;
            const index = models.findIndex(
              (model) =>
                model.credential_id === item.credential_id &&
                model.model_name === item.model_name,
            );
            if (index >= 0) {
              const existing = models[index];
              if (!existing.protocols.includes(item.protocol))
                models[index] = {
                  ...existing,
                  protocols: [...existing.protocols, item.protocol],
                };
              continue;
            }
            const model = {
              credential_id: item.credential_id,
              model_name: item.model_name,
              enabled:
                enabledByCredential
                  .get(item.credential_id)
                  ?.get(item.model_name) ?? true,
              protocols: [item.protocol],
              modelIdsByProtocol: {},
              context_window: item.context_window,
              upstream_context_window: null,
            };
            models.push(model);
          }
          return { ...config, models };
        }),
      };
      return { ...next, protocolConfigs: rebuildProtocolConfigs(next) };
    });

    const contextNames = [
      ...new Set(
        newModels
          .filter((item) => item.context_window === null)
          .map((item) => item.model_name),
      ),
    ];
    if (!contextNames.length) return;
    const controller = new AbortController();
    contextController.current = controller;
    setDetectingContext(true);
    const { signal } = controller;
    const progress = toast.loading(
      locale === "zh-CN"
        ? "正在后台识别上下文"
        : "Detecting context windows in the background",
    );
    const requests = Array.from(
      { length: Math.ceil(contextNames.length / CONTEXT_DETECTION_CHUNK_SIZE) },
      (_, index) =>
        apiRequest<Record<string, number | null>>(
          "/admin/model-context-detections",
          {
            method: "POST",
            signal,
            body: JSON.stringify({
              model_names: contextNames.slice(
                index * CONTEXT_DETECTION_CHUNK_SIZE,
                (index + 1) * CONTEXT_DETECTION_CHUNK_SIZE,
              ),
            }),
          },
        ).then((windows) => {
          if (signal.aborted) return;
          setForm((current) => {
            if (signal.aborted) return current;
            return {
              ...current,
              protocolConfigs: current.protocolConfigs.map((config) => ({
                ...config,
                models: config.models.map((model) => {
                  const key = protocolConfigModelKey(config, model);
                  const contextWindow = windows[model.model_name];
                  return addedSources.has(key) &&
                    model.context_window === null &&
                    contextWindow != null
                    ? { ...model, context_window: contextWindow }
                    : model;
                }),
              })),
            };
          });
        }),
    );
    void Promise.allSettled(requests)
      .then((results) => {
        if (signal.aborted) return;
        const failure = results.find((result) => result.status === "rejected");
        if (failure)
          toast.warning(
            locale === "zh-CN"
              ? "部分上下文未能自动识别，可稍后重试"
              : "Some context windows could not be detected; retry later",
            { description: getApiErrorMessage(failure.reason, "") },
          );
      })
      .finally(() => {
        toast.dismiss(progress);
        if (contextController.current === controller) {
          contextController.current = null;
          setDetectingContext(false);
        }
      });
  }

  async function applyModelPattern(
    credentialId: string,
    pattern: string,
    signal: AbortSignal,
  ): Promise<boolean> {
    if (
      signal.aborted ||
      contextController.current ||
      protocolController.current
    )
      return false;
    const trimmed = pattern.trim();
    if (!trimmed) return false;
    const rule = { credentialId, pattern: trimmed };
    const catalog = await discoverRemoteCatalog(signal, rule);
    if (!catalog || signal.aborted) return false;
    if (!catalog.items.length) {
      toast.info(
        locale === "zh-CN" ? "没有找到匹配的模型" : "No matching models found",
      );
      return false;
    }
    importRemoteModels(catalog.items);
    return true;
  }

  /** Probes selected models sequentially by URL and applies only verified protocols. */
  async function detectModelProtocols(keys: string[]) {
    if (
      contextController.current ||
      protocolController.current ||
      !keys.length
    ) {
      return;
    }
    const selected = new Set(keys);
    const { hasSelectedModel, targets } = buildProtocolDetectionTargets(
      form,
      selected,
    );
    if (!hasSelectedModel) return;
    if (!targets.length) {
      toast.error(
        locale === "zh-CN"
          ? "请先填写有效的渠道地址和 API Key"
          : "Enter a valid channel URL and API key first",
      );
      return;
    }

    const buildPayload = createProtocolDetectionPayloadBuilder(form);
    const originals = captureOriginalModelProtocols(form);
    const totalProbes = targets.reduce(
      (total, target) => total + target.modelNames.length,
      0,
    );

    const controller = new AbortController();
    protocolController.current = controller;
    setDetectionProgress({ completed: 0, total: totalProbes });
    const { signal } = controller;

    const detectedModels = new Set<string>();
    let completed = 0;
    let unverifiedCount = 0;
    let firstReason = "";

    try {
      for (const target of targets) {
        if (signal.aborted) return;
        for (
          let offset = 0;
          offset < target.modelNames.length;
          offset += PROTOCOL_DETECTION_CHUNK_SIZE
        ) {
          if (signal.aborted) return;
          const chunk = target.modelNames.slice(
            offset,
            offset + PROTOCOL_DETECTION_CHUNK_SIZE,
          );
          let values: SiteModelProtocolDetectionResult[];
          try {
            values = await apiRequest<SiteModelProtocolDetectionResult[]>(
              "/admin/site-model-protocol-detections",
              {
                method: "POST",
                signal,
                body: JSON.stringify(buildPayload(target, chunk)),
              },
            );
          } catch (error) {
            if (signal.aborted) return;
            const remaining = target.modelNames.length - offset;
            unverifiedCount += remaining;
            completed += remaining;
            firstReason ||= getApiErrorMessage(error, "");
            setDetectionProgress({ completed, total: totalProbes });
            break;
          }
          if (signal.aborted) return;

          const outcome = parseProtocolDetectionChunk(
            values,
            chunk.length,
            target.endpointKind,
          );
          unverifiedCount += outcome.unverifiedCount;
          firstReason ||= outcome.firstReason;
          if (outcome.detectedByModel.size > 0) {
            for (const name of outcome.detectedByModel.keys()) {
              detectedModels.add(name);
            }
            setForm((current) =>
              signal.aborted
                ? current
                : applyDetectedProtocols(
                    current,
                    target.configId,
                    selected,
                    originals,
                    outcome.detectedByModel,
                  ),
            );
          }

          if (outcome.aborted) {
            const skipped = target.modelNames.length - (offset + chunk.length);
            unverifiedCount += skipped;
            completed += chunk.length + skipped;
            setDetectionProgress({ completed, total: totalProbes });
            break;
          }
          completed += chunk.length;
          setDetectionProgress({ completed, total: totalProbes });
        }
      }
    } finally {
      if (protocolController.current === controller) {
        protocolController.current = null;
        setDetectionProgress(null);
      }
    }

    if (signal.aborted) return;

    const summary = formatProtocolDetectionToast(
      detectedModels.size,
      unverifiedCount,
      firstReason,
      locale,
    );
    if (summary.kind === "success") {
      toast.success(summary.message);
    } else {
      toast.warning(
        summary.message,
        summary.description ? { description: summary.description } : undefined,
      );
    }
  }

  return {
    fetching,
    detecting,
    detectionProgress,
    cancelProtocolDetection,
    discoverRemoteCatalog,
    applyModelPattern,
    importRemoteModels,
    detectModelProtocols,
  };
}
