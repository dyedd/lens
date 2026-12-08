// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChannelModelSyncResponse } from "@/lib/api/sites";
import { formatRunSummary, ModelSyncRunsSheet } from "./ModelSyncRunsSheet";

let root: Root | undefined;
let container: HTMLDivElement | undefined;
let queryClient: QueryClient;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
});

afterEach(async () => {
  if (root) {
    await act(async () => root?.unmount());
  }
  root = undefined;
  container?.remove();
  container = undefined;
  queryClient?.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function makeSyncRun(
  overrides: Partial<ChannelModelSyncResponse> = {},
): ChannelModelSyncResponse {
  return {
    id: "run-1",
    started_at: "2026-12-08T00:00:00Z",
    finished_at: "2026-12-08T00:00:01Z",
    items: [],
    groups: {
      added: [],
      removed: [],
      created_groups: [],
      pending: [],
    },
    ...overrides,
  };
}

describe("ModelSyncRunsSheet", () => {
  it("summarizes group-only member additions and removals instead of reporting no changes", () => {
    const run = makeSyncRun({
      groups: {
        added: [
          {
            group_id: "g-1",
            group_name: "gpt-4o",
            channel_id: "pc-1_openai_chat",
            channel_name: "Primary",
            credential_id: "cred-1",
            credential_name: "Key 1",
            model_name: "gpt-4o",
            source: "placement",
          },
        ],
        removed: [
          {
            group_id: "g-2",
            group_name: "gpt-3.5",
            channel_id: "pc-1_openai_chat",
            channel_name: "Primary",
            credential_id: "cred-1",
            credential_name: "Key 1",
            model_name: "gpt-3.5",
            source: "manual",
          },
          {
            group_id: "g-3",
            group_name: "legacy",
            channel_id: "pc-1_openai_chat",
            channel_name: "Primary",
            credential_id: "cred-1",
            credential_name: "Key 1",
            model_name: "gpt-3.5",
            source: "placement",
          },
        ],
        created_groups: [],
        pending: [],
      },
    });

    expect(formatRunSummary(run, "zh-CN")).toBe("加入 1 · 移出 2");
    expect(formatRunSummary(run, "en-US")).toBe("1 joined · 2 removed");
  });

  it("renders duplicate lines across multiple URLs without React key warnings", async () => {
    const run = makeSyncRun({
      items: [
        {
          site_id: "site-1",
          site_name: "Primary",
          protocol_config_id: "pc-1",
          credential_id: "cred-1",
          credential_name: "Key 1",
          status: "updated",
          error: "",
          missing: ["retired-model"],
        },
        {
          site_id: "site-1",
          site_name: "Primary",
          protocol_config_id: "pc-2",
          credential_id: "cred-1",
          credential_name: "Key 1",
          status: "updated",
          error: "",
          missing: ["retired-model"],
        },
      ],
    });
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/admin/model-sync-runs")) {
          return Response.json([run]);
        }
        return Response.json({ time_zone: "UTC" });
      }),
    );

    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    await act(async () => {
      root?.render(
        <QueryClientProvider client={queryClient}>
          <ModelSyncRunsSheet open locale="en-US" onOpenChange={() => {}} />
        </QueryClientProvider>,
      );
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });

    const trigger = document.body.querySelector("button[aria-expanded]");
    expect(trigger).not.toBeNull();
    await act(async () => {
      trigger?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    const lines = Array.from(document.body.querySelectorAll("li")).map(
      (element) => element.textContent,
    );
    expect(lines).toEqual([
      "Primary · Key 1：retired-model",
      "Primary · Key 1：retired-model",
    ]);
    expect(errorSpy).not.toHaveBeenCalled();
  });
});
