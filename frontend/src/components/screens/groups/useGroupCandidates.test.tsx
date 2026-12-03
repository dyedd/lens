// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, type SetStateAction } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import type { ModelGroupCandidateItem } from "@/lib/api/groups";
import { EMPTY_FORM, type FormState } from "./groupTypes";
import { candidatePayloadToFormItems } from "./groupView";
import { useGroupCandidates } from "./useGroupCandidates";

afterEach(() => vi.unstubAllGlobals());

function candidate(
  modelName: string,
  credentialId: string,
  channelId = "channel",
): ModelGroupCandidateItem {
  return {
    site_id: "site",
    channel_name: "Channel",
    credential_id: credentialId,
    credential_name: "",
    credential_number: 1,
    credential_mask: "",
    rate_multiplier: null,
    rate_source: "none",
    base_url: "https://models.test",
    model_name: modelName,
    protocol_config_id: channelId,
    protocols: ["openai_chat"],
    items: [
      {
        channel_id: channelId,
        credential_id: credentialId,
        model_name: modelName,
        enabled: true,
        protocol_config_id: channelId,
        protocol: "openai_chat",
      },
    ],
  };
}

it("adds the filtered candidates in order in one form update", () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const alreadySelected = candidate("match-existing", "key-a");
  const [existing] = candidatePayloadToFormItems(alreadySelected);
  const [restored] = candidatePayloadToFormItems(
    candidate("match-first", "key-a", "other-channel"),
  );
  const [stillExcluded] = candidatePayloadToFormItems(
    candidate("match-first", "key-b"),
  );
  const firstMatch = candidate("match-first", "key-a");
  const candidates = [
    alreadySelected,
    candidate("unrelated", "key-a"),
    { ...firstMatch, items: [...firstMatch.items, ...firstMatch.items] },
    candidate("match-second", "key-b"),
  ];
  let form: FormState = {
    ...EMPTY_FORM,
    items: [{ ...existing, enabled: false }],
    excluded_items: [restored, stillExcluded],
  };
  const setForm = vi.fn((update: SetStateAction<FormState>) => {
    form = typeof update === "function" ? update(form) : update;
  });
  const queryClient = new QueryClient();
  queryClient.setQueryDefaults(["group-candidates"], {
    initialData: { candidates, evaluated_items: [] },
    staleTime: Infinity,
  });

  let actions: ReturnType<typeof useGroupCandidates>;
  function Harness() {
    actions = useGroupCandidates({
      dialogOpen: true,
      editingId: null,
      form,
      locale: "en-US",
      setForm,
    });
    return null;
  }

  const root = createRoot(document.createElement("div"));
  try {
    act(() => {
      root.render(
        <QueryClientProvider client={queryClient}>
          <Harness />
        </QueryClientProvider>,
      );
    });
    act(() => actions.setCandidateSearch("match-"));
    act(() => actions.addAllVisibleCandidates());

    expect(
      form.items.map(({ model_name, enabled }) => [model_name, enabled]),
    ).toEqual([
      ["match-existing", false],
      ["match-first", true],
      ["match-second", true],
    ]);
    expect(form.excluded_items).toEqual([stillExcluded]);
    expect(setForm).toHaveBeenCalledOnce();
  } finally {
    act(() => root.unmount());
    queryClient.clear();
  }
});
