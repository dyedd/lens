import { afterEach, describe, expect, it, vi } from "vitest";
import {
  formatErrorDisplay,
  formatErrorSummary,
  parseAggregatedErrorSegments,
  parseErrorDetail,
  privacyOutcomeLabel,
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

  it("formats aggregated multi-channel errors and trailing cooldown notes", () => {
    const raw =
      'chatflowsai: {"error": {"message": "Service temporarily unavailable", "type": "api_error"}}; 大肥鱼公益apikey: {"error": {"message": "All available accounts are currently rate-limited. Please retry later.", "type": "rate_limit_error"}} (rate_limit, 181s left)';

    expect(formatErrorSummary(raw)).toBe(
      [
        "chatflowsai: Service temporarily unavailable",
        "大肥鱼公益apikey: All available accounts are currently rate-limited. Please retry later. (rate_limit, 181s left)",
      ].join("\n"),
    );

    expect(parseAggregatedErrorSegments(raw)).toEqual([
      {
        channel: "chatflowsai",
        detail: {
          summary: "Service temporarily unavailable",
          cooldownNote: null,
          rawDisplay: JSON.stringify(
            {
              error: {
                message: "Service temporarily unavailable",
                type: "api_error",
              },
            },
            null,
            2,
          ),
          hasRawDetail: true,
        },
      },
      {
        channel: "大肥鱼公益apikey",
        detail: {
          summary:
            "All available accounts are currently rate-limited. Please retry later.",
          cooldownNote: "rate_limit, 181s left",
          rawDisplay: JSON.stringify(
            {
              error: {
                message:
                  "All available accounts are currently rate-limited. Please retry later.",
                type: "rate_limit_error",
              },
            },
            null,
            2,
          ),
          hasRawDetail: true,
        },
      },
    ]);
  });

  it("preserves semicolons inside JSON error messages when splitting segments", () => {
    const raw =
      'channelA: {"error":{"message":"part 1; part 2"}}; channelB: {"error":{"message":"timeout"}}';
    expect(parseAggregatedErrorSegments(raw).map((s) => s.channel)).toEqual([
      "channelA",
      "channelB",
    ]);
    expect(
      parseErrorDetail('{"error":{"message":"part 1; part 2"}}').summary,
    ).toBe("part 1; part 2");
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
});
