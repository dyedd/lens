// @vitest-environment jsdom

import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "./Select";

const originalScrollIntoView = Element.prototype.scrollIntoView;

afterEach(() => {
  Element.prototype.scrollIntoView = originalScrollIntoView;
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("Select", () => {
  it("preserves trigger/value truncation and constrains open content max-width with wrapping items", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    Element.prototype.scrollIntoView = vi.fn();
    const container = document.createElement("div");
    document.body.append(container);
    const root = createRoot(container);

    const longUrl =
      "https://very-long-upstream-gateway.example.com/v1/chat/completions/enterprise-endpoint";

    try {
      await act(async () => {
        root.render(
          <Select open value="long" onValueChange={() => {}}>
            <SelectTrigger aria-label="Endpoint">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="long">{longUrl}</SelectItem>
              <SelectItem value="short">Default</SelectItem>
            </SelectContent>
          </Select>,
        );
      });

      const trigger = container.querySelector('[data-slot="select-trigger"]');
      const value = container.querySelector('[data-slot="select-value"]');
      expect(trigger).not.toBeNull();
      expect(value).not.toBeNull();
      expect(trigger?.className).toContain("min-w-0");
      expect(trigger?.className).toContain("overflow-hidden");
      expect(trigger?.className).toContain(
        "[&_[data-slot=select-value]]:min-w-0",
      );
      expect(trigger?.className).toContain(
        "[&_[data-slot=select-value]]:truncate",
      );
      expect(value?.textContent).toBe(longUrl);

      const content = document.querySelector('[data-slot="select-content"]');
      expect(content).not.toBeNull();
      expect(content?.className).toContain("max-w-[calc(100vw-2rem)]");

      const items = Array.from(
        document.querySelectorAll('[data-slot="select-item"]'),
      );
      expect(items).toHaveLength(2);
      expect(items[0]?.className).toContain("min-h-8");
      expect(items[0]?.className).not.toMatch(/(^|\s)h-8(\s|$)/);
      expect(items[0]?.className).toContain("[&>span:first-child]:min-w-0");
      expect(items[0]?.className).toContain("[&>span:first-child]:break-words");
      expect(items[0]?.className).toContain(
        "[&>span:first-child]:[overflow-wrap:anywhere]",
      );
      const itemText = items[0]?.querySelector("span");
      expect(itemText?.textContent).toBe(longUrl);
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });
});
