import { afterEach, describe, expect, it, vi } from "vitest";
import { isPrivacyHit } from "@/lib/api/privacy";
import {
  formatErrorDisplay,
  formatErrorSummary,
  parseAggregatedErrorSegments,
  parseErrorDetail,
} from "@/lib/errorFormatting";
import {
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

    expect(formatErrorSummary('{"code":503}')).toBe("code: 503");
    expect(parse).toHaveBeenCalledTimes(1);
  });

  it("summarizes non-standard JSON and FastAPI validation payloads concisely", () => {
    expect(
      formatErrorSummary(
        '{"detail":[{"type":"missing","loc":["body","model"],"msg":"Field required","input":{}}]}',
      ),
    ).toBe("body.model: Field required");
    expect(
      parseErrorDetail('{"error":{"code":429,"type":"rate_limit_error"}}'),
    ).toMatchObject({
      summary: "code: 429, type: rate_limit_error",
      hasRawDetail: true,
    });
    expect(formatErrorSummary('[{"message":"Upstream rejected"}]')).toBe(
      "Upstream rejected",
    );
    expect(formatErrorSummary("{}")).toBe("{}");
    expect(formatErrorSummary("[]")).toBe("[]");
  });

  it("extracts readable summaries from HTML error payloads", () => {
    const nginxHtml =
      "<!DOCTYPE html><html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center><hr><center>nginx</center></body></html>";
    expect(formatErrorSummary(nginxHtml)).toBe("502 Bad Gateway");
    expect(parseErrorDetail(nginxHtml)).toMatchObject({
      summary: "502 Bad Gateway",
      hasRawDetail: true,
    });

    expect(
      formatErrorSummary(
        "<html><body><h1>Service Unavailable</h1><p>Try again later</p></body></html>",
      ),
    ).toBe("Service Unavailable");

    expect(
      formatErrorSummary(
        "<html><head><style>body{color:red}</style></head><body><script>bad()</script><p>Gateway &amp; proxy timeout</p></body></html>",
      ),
    ).toBe("Gateway & proxy timeout");

    expect(formatErrorSummary("<html><head></head><body></body></html>")).toBe(
      "HTML error response",
    );

    expect(parseAggregatedErrorSegments('ch-a: {"code":503}')).toMatchObject([
      {
        channel: "ch-a",
        detail: {
          summary: "code: 503",
          hasRawDetail: true,
        },
      },
    ]);

    expect(
      parseAggregatedErrorSegments(
        'ch-a: <!DOCTYPE html><html><title>502 Bad Gateway</title></html>; ch-b: {"detail":[{"loc":["body","model"],"msg":"Field required"}]}',
      ),
    ).toMatchObject([
      {
        channel: "ch-a",
        detail: {
          summary: "502 Bad Gateway",
          hasRawDetail: true,
        },
      },
      {
        channel: "ch-b",
        detail: {
          summary: "body.model: Field required",
          hasRawDetail: true,
        },
      },
    ]);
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
