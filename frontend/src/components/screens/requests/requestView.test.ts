import { afterEach, describe, expect, it, vi } from "vitest";
import { isPrivacyHit } from "@/lib/api/privacy";
import {
  formatErrorDisplay,
  formatErrorSummary,
  privacyOutcomeLabel,
  privacyPlaceholderKindLabel,
} from "./requestView";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("request error formatting", () => {
  it("extracts a known message from common JSON error shapes", () => {
    expect(formatErrorSummary('{"error":{"message":"Upstream failed"}}')).toBe(
      "Upstream failed",
    );
  });

  it("formats prefixed JSON and preserves the parsed value", () => {
    expect(
      formatErrorDisplay('Gateway returned: {"code":503,"message":"Busy"}'),
    ).toBe(JSON.stringify({ code: 503, message: "Busy" }, null, 2));
  });

  it("does not parse the same JSON payload again for a summary fallback", () => {
    const parse = vi.spyOn(JSON, "parse");

    expect(formatErrorSummary('{"code":503}')).toBe("{");
    expect(parse).toHaveBeenCalledTimes(1);
  });

  it("formats HTML boundaries and leaves plain text unchanged", () => {
    expect(
      formatErrorDisplay(
        "<html><body><p>Failed</p><p>Try again</p></body></html>",
      ),
    ).toBe(
      "<html>\n<body>\n<p>Failed</p>\n\n<p>Try again</p>\n\n</body>\n</html>",
    );
    expect(formatErrorDisplay("Connection timed out")).toBe(
      "Connection timed out",
    );
    expect(formatErrorSummary("Connection timed out")).toBe(
      "Connection timed out",
    );
  });
});

describe("privacy outcome labels", () => {
  it.each([
    ["detection_error", null, 0, "隐私检测失败"],
    ["history_error", null, 0, "隐私历史校验失败"],
    ["restoration_error", "mask", 1, "响应内容还原失败"],
  ] as const)(
    "shows %s",
    (privacy_status, privacy_action, privacy_count, expected) => {
      expect(
        privacyOutcomeLabel(
          { privacy_status, privacy_action, privacy_count },
          "zh-CN",
        ),
      ).toBe(expected);
    },
  );

  it("maps compact privacy placeholders to fine-grained kind labels", () => {
    expect(privacyPlaceholderKindLabel("[[Le123456789]]", "zh-CN")).toBe(
      "邮箱",
    );
    expect(privacyPlaceholderKindLabel("[[Lk123456789012]]", "en-US")).toBe(
      "API key",
    );
    expect(privacyPlaceholderKindLabel("[[Lx123456789]]", "zh-CN")).toBe(
      "自定义",
    );
    expect(
      privacyPlaceholderKindLabel("not-a-placeholder", "zh-CN"),
    ).toBeNull();
  });

  it("validates privacy hit items while keeping legacy hits without items valid", () => {
    expect(
      isPrivacyHit({
        category: "personal",
        action: "mask",
        count: 1,
        placeholders: ["[[Le123456789]]"],
        items: [{ placeholder: "[[Le123456789]]", original: "a@b.example" }],
      }),
    ).toBe(true);
    expect(
      isPrivacyHit({
        category: "personal",
        action: "mask",
        count: 1,
        placeholders: ["[[Le123456789]]"],
      }),
    ).toBe(true);
    expect(
      isPrivacyHit({
        category: "personal",
        action: "mask",
        count: 1,
        placeholders: ["[[Le123456789]]"],
        items: [{ placeholder: "[[Le123456789]]" }],
      }),
    ).toBe(false);
  });
});
