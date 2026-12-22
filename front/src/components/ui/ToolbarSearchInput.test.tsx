// @vitest-environment jsdom

import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToolbarSearchInput } from "./ToolbarSearchInput";

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("ToolbarSearchInput", () => {
  it("switches padding based on value, detaches from ancestor forms, and triggers clear", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const onChange = vi.fn();
    const onClear = vi.fn();
    const onFormSubmit = vi.fn((event: SubmitEvent) => event.preventDefault());
    const container = document.createElement("div");
    document.body.append(container);
    const root = createRoot(container);

    try {
      await act(async () => {
        root.render(
          <form onSubmit={(event) => onFormSubmit(event.nativeEvent)}>
            <ToolbarSearchInput
              value=""
              onChange={onChange}
              onClear={onClear}
              placeholder="Search models"
              clearLabel="Clear search"
            />
          </form>,
        );
      });

      const input = container.querySelector<HTMLInputElement>(
        'input[type="search"]',
      );
      expect(input).not.toBeNull();
      expect(input?.getAttribute("form")).toBe("lens-toolbar-search-unbound");
      expect(input?.className).toContain("pl-9");
      expect(input?.className).toContain("pr-field");
      expect(input?.className).toContain(
        "[&::-webkit-search-cancel-button]:hidden",
      );
      expect(
        container.querySelector('button[aria-label="Clear search"]'),
      ).toBeNull();

      await act(async () => {
        root.render(
          <form onSubmit={(event) => onFormSubmit(event.nativeEvent)}>
            <ToolbarSearchInput
              value="gpt-4o"
              onChange={onChange}
              onClear={onClear}
              placeholder="Search models"
              clearLabel="Clear search"
            />
          </form>,
        );
      });

      expect(input?.className).toContain("pr-9");
      expect(input?.className).not.toMatch(/(^|\s)pr-field(\s|$)/);

      const clearBtn = container.querySelector<HTMLButtonElement>(
        'button[aria-label="Clear search"]',
      );
      expect(clearBtn).not.toBeNull();
      await act(async () => {
        clearBtn?.click();
      });
      expect(onClear).toHaveBeenCalledTimes(1);
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });

  it("prevents Enter propagation unless IME composition is active", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const parentKeyDown = vi.fn();
    const container = document.createElement("div");
    document.body.append(container);
    const root = createRoot(container);

    try {
      await act(async () => {
        root.render(
          <form onKeyDown={parentKeyDown}>
            <ToolbarSearchInput
              value="claude"
              onChange={() => {}}
              onClear={() => {}}
              placeholder="Search"
              clearLabel="Clear"
            />
          </form>,
        );
      });

      const input = container.querySelector<HTMLInputElement>(
        'input[type="search"]',
      );
      expect(input).not.toBeNull();

      const normalEnter = new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
      });
      await act(async () => {
        input?.dispatchEvent(normalEnter);
      });
      expect(normalEnter.defaultPrevented).toBe(true);
      expect(parentKeyDown).not.toHaveBeenCalled();

      const composingEnter = new KeyboardEvent("keydown", {
        key: "Enter",
        isComposing: true,
        bubbles: true,
        cancelable: true,
      });
      await act(async () => {
        input?.dispatchEvent(composingEnter);
      });
      expect(composingEnter.defaultPrevented).toBe(false);
      expect(parentKeyDown).toHaveBeenCalledTimes(1);
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });
});
