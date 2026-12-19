// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/Tooltip";
import type { ProtocolKind } from "@/lib/api/protocols";
import type {
  SiteModelProtocolDetectionPayload,
  SiteModelProtocolDetectionResult,
} from "@/lib/api/sites";
import { ChannelModelsDialog } from "./ChannelModelsDialog";
import { ChannelRemoteModelsDialog } from "./ChannelRemoteModelsDialog";
import { emptyForm } from "./channelForm";
import type {
  FormCredential,
  FormModel,
  FormState,
  PickerModelItem,
} from "./channelTypes";
import { useAggregatedModels } from "./useAggregatedModels";
import { useChannelModelPicker } from "./useChannelModelPicker";

const API_URLS = [
  { id: "url-primary", url: "https://primary.example/v1", kind: "default" },
  { id: "url-secondary", url: "https://secondary.example/v1", kind: "default" },
] as const;

function createCredential(
  id: string,
  name: string,
  apiKey: string,
): FormCredential {
  return {
    id,
    name,
    api_key: apiKey,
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

function createFormModel(
  credentialId: string,
  modelName: string,
  enabled = true,
): FormModel {
  return {
    credential_id: credentialId,
    model_name: modelName,
    enabled,
    protocols: ["openai_chat"],
    modelIdsByProtocol: {},
    context_window: null,
    upstream_context_window: null,
  };
}

function numberedModelNames(count: number) {
  return Array.from(
    { length: count },
    (_, index) => `model-${String(index + 1).padStart(2, "0")}`,
  );
}

function detectionResult(
  modelName: string,
  protocols: ProtocolKind[],
  status: SiteModelProtocolDetectionResult["status"] = "detected",
  reason = "",
): SiteModelProtocolDetectionResult {
  return { model_name: modelName, protocols, status, reason };
}

function parseRequestBody<T>(init?: RequestInit): T {
  return JSON.parse(String(init?.body)) as T;
}

function createChannelForm(existingEnabled = true): FormState {
  const form = emptyForm();
  form.name = "Primary";
  form.base_urls = API_URLS.map((item) => ({ ...item }));
  form.credentials = [
    createCredential("credential-primary", "Primary key", "test-key"),
  ];
  form.protocolConfigs = API_URLS.map((item, index) => ({
    id: `protocol-${index + 1}`,
    base_url_id: item.id,
    credential_ids: ["credential-primary"],
    protocols: ["openai_chat"],
    models:
      index === 1 && !existingEnabled
        ? [createFormModel("credential-primary", "model-from-primary", false)]
        : [],
  }));
  return form;
}

function createModelResult() {
  return [
    {
      credential_id: "credential-primary",
      credential_name: "Primary key",
      model_name: "model-from-primary",
      protocol: "openai_chat",
      context_window: 32_768,
    },
  ];
}

function PickerWorkflow({
  onImport,
  initialForm,
  autoDetectOnImport = false,
}: {
  onImport: (items: PickerModelItem[]) => void;
  initialForm: FormState;
  autoDetectOnImport?: boolean;
}) {
  const [form, setForm] = useState(initialForm);
  const [remoteOpen, setRemoteOpen] = useState(false);
  const picker = useChannelModelPicker({
    form,
    setForm,
    sessionKey: "create-channel",
    locale: "en-US",
  });
  const overviewModels = useAggregatedModels(form, "en-US");

  return (
    <>
      <output data-testid="channel-models">
        {form.protocolConfigs
          .flatMap((config) => config.models.map((model) => model.model_name))
          .join(",")}
      </output>
      <output data-testid="model-enablements">
        {form.protocolConfigs
          .flatMap((config) => config.models)
          .map((model) => `${model.model_name}:${model.enabled}`)
          .join(",")}
      </output>
      <output data-testid="model-protocols">
        {form.protocolConfigs
          .flatMap((config) =>
            config.models.map(
              (model) =>
                `${config.id}/${model.credential_id}/${model.model_name}:${model.protocols.join("+")}`,
            ),
          )
          .join("|")}
      </output>
      <ChannelModelsDialog
        open
        locale="en-US"
        channelName={form.name}
        supportsModelListing={form.supports_model_listing}
        models={overviewModels}
        saving={false}
        fetching={picker.fetching}
        onOpenChange={() => {}}
        onSave={() => {}}
        onToggleEnabled={() => {}}
        onUpdateProtocols={() => {}}
        onUpdateContextWindow={() => {}}
        onDelete={() => {}}
        onTest={() => {}}
        testing={false}
        detectionProgress={picker.detectionProgress}
        onDetectProtocols={picker.detectModelProtocols}
        onCancelDetect={picker.cancelProtocolDetection}
        onOpenRemote={() => setRemoteOpen(true)}
        credentialOptions={form.credentials.map((credential) => ({
          id: credential.id,
          label: credential.name || credential.id,
        }))}
        onApplyModelPattern={picker.applyModelPattern}
      >
        <ChannelRemoteModelsDialog
          open={remoteOpen}
          locale="en-US"
          channelName={form.name}
          loading={picker.fetching}
          onOpenChange={setRemoteOpen}
          onLoad={picker.discoverRemoteCatalog}
          onImport={(items) => {
            picker.importRemoteModels(items, autoDetectOnImport);
            onImport(items);
          }}
        />
      </ChannelModelsDialog>
    </>
  );
}

let root: Root | undefined;
let container: HTMLDivElement | undefined;
let queryClient: QueryClient;

function findButton(label: string) {
  return Array.from(document.querySelectorAll("button")).find(
    (button) =>
      (button.getAttribute("aria-label") ?? button.textContent?.trim()) ===
      label,
  );
}

async function clickButton(label: string) {
  const button = findButton(label);
  expect(button, `Expected a button containing "${label}"`).toBeDefined();
  await act(async () => button?.click());
}

async function waitFor(condition: () => boolean) {
  await act(async () => {
    const deadline = Date.now() + 3_000;
    while (!condition() && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
  });
  expect(condition()).toBe(true);
}

async function renderWorkflow(
  onImport = vi.fn(),
  initialForm = createChannelForm(),
  autoDetectOnImport = false,
) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  await act(async () => {
    root?.render(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <PickerWorkflow
            initialForm={initialForm}
            onImport={onImport}
            autoDetectOnImport={autoDetectOnImport}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );
  });
  return onImport;
}

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal(
    "ResizeObserver",
    class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("PointerEvent", MouseEvent);
  Element.prototype.scrollIntoView = vi.fn();
  window.scrollTo = vi.fn();
});

afterEach(async () => {
  if (root) {
    await act(async () => root?.unmount());
  }
  root = undefined;
  container?.remove();
  container = undefined;
  queryClient.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("channel model discovery workflow", () => {
  it("imports results from a successful URL when another URL fails", async () => {
    const requestedUrls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const payload = parseRequestBody<{ base_url_id: string }>(init);
        requestedUrls.push(payload.base_url_id);
        if (payload.base_url_id === "url-secondary") {
          return Response.json(
            { error: { message: "Secondary URL failed" } },
            { status: 503 },
          );
        }
        return Response.json(createModelResult());
      }),
    );
    const onImport = await renderWorkflow();

    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("model-from-primary")));
    expect(requestedUrls).toEqual(["url-primary", "url-secondary"]);
    await clickButton("model-from-primary");
    await clickButton("Add selected 1");
    await waitFor(() => screenText("channel-models") === "model-from-primary");
    expect(onImport).toHaveBeenCalledWith([
      expect.objectContaining({
        model_name: "model-from-primary",
        protocol_config_id: "protocol-1",
      }),
    ]);
  });

  it("lets users edit and save a model without a context window or extra requests on import", async () => {
    const fetchModels = vi.fn(async () =>
      Response.json([{ ...createModelResult()[0], context_window: null }]),
    );
    vi.stubGlobal("fetch", fetchModels);
    await renderWorkflow();

    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("model-from-primary")));
    await clickButton("model-from-primary");
    fetchModels.mockClear();
    await clickButton("Add selected 1");

    expect(fetchModels).not.toHaveBeenCalled();
    expect(findButton("OpenAI Responses")?.getAttribute("disabled")).toBe(null);
    expect(findButton("Save")?.disabled).toBe(false);
    expect(screenText("model-protocols")).toBe(
      "protocol-1/credential-primary/model-from-primary:openai_chat|protocol-2/credential-primary/model-from-primary:openai_chat",
    );
  });

  it("automatically detects protocols after importing the model list", async () => {
    const requests: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push(url);
        if (url.endsWith("site-model-protocol-detections")) {
          const payload =
            parseRequestBody<SiteModelProtocolDetectionPayload>(init);
          return Response.json(
            payload.model_names.map((modelName) =>
              detectionResult(modelName, ["anthropic"]),
            ),
          );
        }
        return Response.json(createModelResult());
      }),
    );

    await renderWorkflow(vi.fn(), createChannelForm(), true);
    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("model-from-primary")));
    await clickButton("model-from-primary");
    await clickButton("Add selected 1");
    await waitFor(
      () =>
        screenText("model-protocols") ===
        "protocol-1/credential-primary/model-from-primary:anthropic|protocol-2/credential-primary/model-from-primary:anthropic",
    );

    expect(
      requests.filter((url) => url.endsWith("site-model-protocol-detections")),
    ).toHaveLength(2);
    expect(screenText("model-protocols")).toBe(
      "protocol-1/credential-primary/model-from-primary:anthropic|protocol-2/credential-primary/model-from-primary:anthropic",
    );
  });

  it("ignores discovery results that arrive after cancel", async () => {
    const pendingResponses: Array<{
      baseUrlId: string;
      resolve: (response: Response) => void;
      signal: AbortSignal;
    }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        const payload = parseRequestBody<{ base_url_id: string }>(init);
        return new Promise<Response>((resolve) => {
          pendingResponses.push({
            baseUrlId: payload.base_url_id,
            resolve,
            signal: init?.signal as AbortSignal,
          });
        });
      }),
    );
    const onImport = await renderWorkflow();

    await clickButton("Fetch model list");
    await waitFor(() => pendingResponses.length === 2);
    await clickButton("Cancel");

    expect(pendingResponses.every((request) => request.signal.aborted)).toBe(
      true,
    );
    await act(async () => {
      for (const request of pendingResponses) {
        request.resolve(Response.json(createModelResult()));
      }
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(screenText("channel-models")).toBe("");
    expect(onImport).not.toHaveBeenCalled();
  });

  it("preserves a disabled model state when importing it into another URL", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json(createModelResult())),
    );
    await renderWorkflow(vi.fn(), createChannelForm(false));

    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("model-from-primary")));
    await clickButton("model-from-primary");
    await clickButton("Add selected 1");
    await waitFor(() => (screenText("channel-models") ?? "").includes(","));

    expect(screenText("model-enablements")).toBe(
      "model-from-primary:false,model-from-primary:false",
    );
  });

  it("drops selections removed by a refreshed upstream catalog", async () => {
    let requestCount = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input: RequestInfo | URL) => {
        requestCount += 1;
        const items = requestCount === 1 ? createModelResult() : [];
        return Response.json(items);
      }),
    );
    const onImport = await renderWorkflow();

    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("model-from-primary")));
    await clickButton("model-from-primary");
    await clickButton("Reload");
    await waitFor(() => Boolean(findButton("Add selected 0")));

    expect(findButton("Add selected 0")?.disabled).toBe(true);
    expect(onImport).not.toHaveBeenCalled();
  });

  it("keeps the model rule open when no catalog entries match", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json([])),
    );
    const onImport = await renderWorkflow();

    await clickButton("Model rule");
    const input = document.querySelector<HTMLTextAreaElement>(
      "#channel-model-pattern",
    );
    expect(input).not.toBeNull();
    await act(async () => {
      if (!input) return;
      const setValue = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      setValue?.call(input, "^missing-model$");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await clickButton("Apply to list");

    expect(document.querySelector("#channel-model-pattern")).not.toBeNull();
    expect(onImport).not.toHaveBeenCalled();
  });

  it("shows protocols only after import and filters incompatible protocols on pinned URLs", async () => {
    const form = createChannelForm();
    form.base_urls = [
      { id: "url-default", url: "https://default.example/v1", kind: "default" },
      {
        id: "url-anthropic",
        url: "https://anthropic.example/v1",
        kind: "anthropic",
      },
    ];
    form.protocolConfigs = [
      {
        id: "protocol-default",
        base_url_id: "url-default",
        credential_ids: ["credential-primary"],
        protocols: ["openai_chat"],
        models: [],
      },
      {
        id: "protocol-anthropic",
        base_url_id: "url-anthropic",
        credential_ids: ["credential-primary"],
        protocols: ["anthropic"],
        models: [],
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          (["openai_chat", "anthropic"] as const).map((protocol) => ({
            credential_id: "credential-primary",
            credential_name: "Primary key",
            model_name: "claude-sonnet-4",
            protocol,
            context_window: 200_000,
          })),
        ),
      ),
    );
    await renderWorkflow(vi.fn(), form);

    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("claude-sonnet-4")));

    const headers = Array.from(document.querySelectorAll("th")).map((cell) =>
      cell.textContent?.trim(),
    );
    expect(headers).not.toContain("Protocol");
    const row = findButton("claude-sonnet-4")?.closest("tr");
    expect(row?.textContent).not.toContain("OpenAI Chat");
    expect(row?.textContent).not.toContain("Anthropic");

    await clickButton("claude-sonnet-4");
    await clickButton("Add selected 1");
    await waitFor(() =>
      (screenText("model-protocols") ?? "").includes("protocol-anthropic"),
    );

    expect(screenText("model-protocols")).toBe(
      "protocol-default/credential-primary/claude-sonnet-4:openai_chat+anthropic|protocol-anthropic/credential-primary/claude-sonnet-4:anthropic",
    );
  });

  it("preserves existing non-default protocols on default URLs during discovery and re-import", async () => {
    const form = createChannelForm();
    form.base_urls = [
      { id: "url-default", url: "https://default.example/v1", kind: "default" },
    ];
    form.protocolConfigs = [
      {
        id: "protocol-default",
        base_url_id: "url-default",
        credential_ids: ["credential-primary"],
        protocols: ["anthropic"],
        models: [
          {
            ...createFormModel("credential-primary", "claude-sonnet-4"),
            protocols: ["anthropic"],
          },
        ],
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          ["claude-sonnet-4", "gpt-4o"].map((modelName) => ({
            credential_id: "credential-primary",
            credential_name: "Primary key",
            model_name: modelName,
            protocol: "openai_chat",
            context_window: 200_000,
          })),
        ),
      ),
    );
    await renderWorkflow(vi.fn(), form);

    await clickButton("Fetch model list");
    await waitFor(() => Boolean(findButton("gpt-4o")));

    expect(findButton("claude-sonnet-4")).toBeUndefined();
    expect(findButton("New (1)")).toBeDefined();
    expect(findButton("Added (1)")).toBeDefined();

    await clickButton("gpt-4o");
    await clickButton("Added (1)");
    const existingRow = findButton("claude-sonnet-4")?.closest("tr");
    expect(existingRow?.textContent).not.toContain("Anthropic");
    expect(existingRow?.textContent).toContain("Added");
    expect(existingRow?.textContent).not.toContain("OpenAI Chat");

    await clickButton("claude-sonnet-4");
    await clickButton("Add selected 2");
    await waitFor(() =>
      (screenText("model-protocols") ?? "").includes("gpt-4o"),
    );

    expect(screenText("model-protocols")).toBe(
      "protocol-default/credential-primary/claude-sonnet-4:anthropic|protocol-default/credential-primary/gpt-4o:openai_chat",
    );
  });
});

function createProbeForm(modelNames: string[], credentialCount = 1): FormState {
  const form = emptyForm();
  form.name = "Probe Channel";
  form.proxy_mode = "custom";
  form.channel_proxy = "http://127.0.0.1:7890";
  form.headersJson = JSON.stringify({ "x-custom-header": "probe-value" });
  form.paramsJson = JSON.stringify({ temperature: 0 });
  form.base_urls = [
    { id: "url-main", url: "https://gateway.example/v1", kind: "default" },
    { id: "url-models", url: "https://models.example/v1", kind: "models" },
  ];
  form.credentials = Array.from({ length: credentialCount }, (_, index) =>
    createCredential(
      `cred-${index + 1}`,
      `Key ${index + 1}`,
      `sk-key-${index + 1}`,
    ),
  );
  form.protocolConfigs = [
    {
      id: "protocol-main",
      base_url_id: "url-main",
      credential_ids: form.credentials.map((credential) => credential.id),
      protocols: ["openai_chat"],
      models: form.credentials.flatMap((credential) =>
        modelNames.map((modelName) =>
          createFormModel(credential.id, modelName),
        ),
      ),
    },
  ];
  return form;
}

describe("channel model protocol detection workflow", () => {
  it("sends full active-probe payload including model_list_url, headers, proxy, and param_override", async () => {
    const payloads: SiteModelProtocolDetectionPayload[] = [];
    const successSpy = vi.spyOn(toast, "success");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        expect(String(input)).toContain(
          "/admin/site-model-protocol-detections",
        );
        payloads.push(
          parseRequestBody<SiteModelProtocolDetectionPayload>(init),
        );
        return Response.json([
          detectionResult("claude-sonnet-4", ["anthropic", "openai_chat"]),
        ]);
      }),
    );

    await renderWorkflow(vi.fn(), createProbeForm(["claude-sonnet-4"]));
    await clickButton("Probe claude-sonnet-4 upstream protocol");
    await waitFor(
      () =>
        screenText("model-protocols") ===
        "protocol-main/cred-1/claude-sonnet-4:anthropic+openai_chat",
    );

    expect(payloads).toEqual([
      {
        supports_model_listing: true,
        base_url_id: "url-main",
        base_url: "https://gateway.example/v1",
        endpoint_kind: "default",
        model_list_url: "https://models.example/v1",
        headers: [
          {
            name: "x-custom-header",
            action: "override",
            value: "probe-value",
          },
        ],
        proxy_mode: "custom",
        channel_proxy: "http://127.0.0.1:7890",
        param_override: [{ path: "temperature", action: "set", value: 0 }],
        credential: {
          id: "cred-1",
          name: "Key 1",
          api_key: "sk-key-1",
          base_url_ids: null,
        },
        model_names: ["claude-sonnet-4"],
      },
    ]);
    expect(successSpy).toHaveBeenCalledWith(
      "Protocols detected (1/1). Save to apply.",
    );
  });

  it("counts the same model on two addresses as two detection targets", async () => {
    const form = createChannelForm();
    for (const config of form.protocolConfigs) {
      config.models = [createFormModel("credential-primary", "shared-model")];
    }
    const successSpy = vi.spyOn(toast, "success");
    const detect = vi.fn(async () =>
      Response.json([detectionResult("shared-model", ["anthropic"])]),
    );
    vi.stubGlobal("fetch", detect);

    await renderWorkflow(vi.fn(), form);
    await clickButton("Probe shared-model upstream protocol");
    await waitFor(() => successSpy.mock.calls.length > 0);
    expect(detect).toHaveBeenCalledTimes(2);
    expect(successSpy).toHaveBeenCalledWith(
      "Protocols detected (2/2). Save to apply.",
    );
  });

  it("chunks 10 models sequentially, deduplicates credentials per URL, and updates all credentials", async () => {
    const modelNames = numberedModelNames(12);
    const pending: Array<{
      payload: SiteModelProtocolDetectionPayload;
      resolve: (results: SiteModelProtocolDetectionResult[]) => void;
    }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        const payload =
          parseRequestBody<SiteModelProtocolDetectionPayload>(init);
        return new Promise<Response>((resolve) => {
          pending.push({
            payload,
            resolve: (results) => resolve(Response.json(results)),
          });
        });
      }),
    );

    await renderWorkflow(vi.fn(), createProbeForm(modelNames, 2));
    await clickButton("Select all models");
    await clickButton("Detect");

    await waitFor(() => pending.length === 1);
    expect(pending[0].payload.credential.id).toBe("cred-1");
    expect(pending[0].payload.model_names).toEqual(modelNames.slice(0, 10));
    expect(findButton("Detecting 0/12")).toBeDefined();
    expect(findButton("Cancel")).toBeDefined();
    expect(findButton("Save")?.disabled).toBe(true);
    expect(findButton("Cancel detection")).toBeUndefined();

    await act(async () => {
      pending[0].resolve(
        pending[0].payload.model_names.map((name) =>
          detectionResult(name, ["anthropic"]),
        ),
      );
    });

    await waitFor(() => pending.length === 2);
    expect(pending[1].payload.model_names).toEqual(modelNames.slice(10));
    expect(findButton("Detecting 10/12")).toBeDefined();
    // Chunk 1 updates both credentials on the same URL immediately.
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-1/model-01:anthropic",
    );
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-2/model-01:anthropic",
    );

    await act(async () => {
      pending[1].resolve(
        pending[1].payload.model_names.map((name) =>
          detectionResult(name, ["openai_responses"]),
        ),
      );
    });

    await waitFor(() => Boolean(findButton("Detect")));
    expect(pending).toHaveLength(2);
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-1/model-12:openai_responses",
    );
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-2/model-12:openai_responses",
    );
  });

  it("keeps inconclusive protocols unchanged and halts remaining chunks on aborted", async () => {
    const modelNames = numberedModelNames(12);
    const warningSpy = vi.spyOn(toast, "warning");
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, init?: RequestInit) => {
        const payload =
          parseRequestBody<SiteModelProtocolDetectionPayload>(init);
        return Response.json(
          payload.model_names.map((name, index) => {
            if (index === 0) return detectionResult(name, ["anthropic"]);
            if (index === 1) {
              return detectionResult(
                name,
                [],
                "inconclusive",
                "Upstream timeout",
              );
            }
            return detectionResult(name, [], "aborted", "Rate limited (429)");
          }),
        );
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    await renderWorkflow(vi.fn(), createProbeForm(modelNames));
    await clickButton("Select all models");
    await clickButton("Detect");

    await waitFor(() => warningSpy.mock.calls.length > 0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-1/model-01:anthropic",
    );
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-1/model-02:openai_chat",
    );
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-1/model-11:openai_chat",
    );
    expect(warningSpy).toHaveBeenCalledWith(
      "Protocols detected (1/12). Other settings kept.",
      { description: "Upstream timeout" },
    );
  });

  it("aborts in-flight protocol detection cleanly when Cancel is clicked", async () => {
    const errorSpy = vi.spyOn(toast, "error");
    const warningSpy = vi.spyOn(toast, "warning");
    let capturedSignal: AbortSignal | undefined;
    let resolveFetch: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      capturedSignal = init?.signal as AbortSignal;
      return new Promise<Response>((resolve) => {
        resolveFetch = resolve;
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await renderWorkflow(vi.fn(), createProbeForm(numberedModelNames(12)));
    await clickButton("Select all models");
    await clickButton("Detect");
    await waitFor(() => Boolean(findButton("Cancel")));

    await clickButton("Cancel");
    expect(capturedSignal?.aborted).toBe(true);
    expect(findButton("Cancel")).toBeUndefined();
    expect(findButton("Detect")?.disabled).toBe(false);

    await act(async () => {
      resolveFetch?.(
        Response.json([detectionResult("model-01", ["anthropic"])]),
      );
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screenText("model-protocols")).toContain(
      "protocol-main/cred-1/model-01:openai_chat",
    );
    expect(errorSpy).not.toHaveBeenCalled();
    expect(warningSpy).not.toHaveBeenCalled();
  });

  it("shows footer progress and cancels cleanly when triggered from a single row", async () => {
    let capturedSignal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        capturedSignal = init?.signal as AbortSignal;
        return new Promise<Response>(() => {});
      }),
    );

    await renderWorkflow(vi.fn(), createProbeForm(["claude-sonnet-4"]));
    await clickButton("Probe claude-sonnet-4 upstream protocol");
    await waitFor(() => Boolean(findButton("Cancel detection")));

    expect(findButton("Detecting 0/1")?.disabled).toBe(true);
    await clickButton("Cancel detection");
    expect(capturedSignal?.aborted).toBe(true);
    expect(findButton("Cancel detection")).toBeUndefined();
    expect(findButton("Save")?.disabled).toBe(false);
  });

  it("shows an error toast without calling upstream when no valid API key exists", async () => {
    const form = createProbeForm(["claude-sonnet-4"]);
    form.credentials[0].api_key = "   ";
    const errorSpy = vi.spyOn(toast, "error");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await renderWorkflow(vi.fn(), form);
    await clickButton("Probe claude-sonnet-4 upstream protocol");

    expect(fetchMock).not.toHaveBeenCalled();
    expect(errorSpy).toHaveBeenCalledWith(
      "Enter a valid channel URL and API key first",
    );
  });
});

function screenText(testId: string) {
  return document.querySelector(`[data-testid="${testId}"]`)?.textContent;
}
