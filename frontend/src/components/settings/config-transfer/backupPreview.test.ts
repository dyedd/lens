import { describe, expect, it } from "vitest";
import { parseBackupPreview } from "./backupPreview";
import { parseBackupPreviewFile } from "./backupPreviewStream";

function streamedFile(rawValue: string, chunkSize: number): File {
  const file = new File([rawValue], "backup.json", {
    type: "application/json",
  });
  Object.defineProperty(file, "stream", {
    value: () =>
      new ReadableStream<Uint8Array>({
        start(controller) {
          const bytes = new TextEncoder().encode(rawValue);
          for (let offset = 0; offset < bytes.length; offset += chunkSize) {
            controller.enqueue(bytes.slice(offset, offset + chunkSize));
          }
          controller.close();
        },
      }),
  });
  return file;
}

describe("parseBackupPreview", () => {
  it("counts supported backup collections and imported statistics", () => {
    const preview = parseBackupPreview(
      JSON.stringify({
        exported_at: "2026-11-22T00:00:00Z",
        lens_version: "1.2.3",
        include_request_logs: true,
        settings: [{}],
        sites: [{}, {}],
        groups: [{}],
        model_prices: [],
        cronjobs: [{}],
        gateway_api_keys: [{}],
        request_logs: [{}, {}],
        stats: {
          imported_total: { requests: 1 },
          imported_daily: [{}],
          request_daily: [{}],
          model_daily: [],
          attribution_hourly: [{}],
        },
      }),
    );

    expect(preview).toMatchObject({
      exported_at: "2026-11-22T00:00:00Z",
      lens_version: "1.2.3",
      include_request_logs: true,
      include_gateway_api_keys: false,
      counts: {
        settings: 1,
        sites: 2,
        groups: 1,
        model_prices: 0,
        cronjobs: 1,
        gateway_api_keys: 1,
        request_logs: 2,
        stats: 4,
      },
    });
  });

  it.each(["[]", "{"])("rejects invalid backup text %s", (text) => {
    expect(() => parseBackupPreview(text)).toThrow("Invalid backup file");
  });

  it("counts arrays while consuming split file chunks", async () => {
    const file = streamedFile(
      JSON.stringify({
        exported_at: "2026-11-22T00:00:00Z",
        lens_version: "1.2.3",
        include_request_logs: true,
        settings: [{ value: "a" }, { value: "b" }],
        request_logs: [{ response_content: "x".repeat(200_000) }, {}],
        stats: {
          imported_total: { request_count: 1 },
          imported_daily: [{}],
          request_daily: [{}],
        },
      }),
      97,
    );

    await expect(parseBackupPreviewFile(file)).resolves.toMatchObject({
      exported_at: "2026-11-22T00:00:00Z",
      lens_version: "1.2.3",
      include_request_logs: true,
      counts: {
        settings: 2,
        request_logs: 2,
        stats: 3,
      },
    });
  });

  it("rejects a non-object root and malformed trailing input", async () => {
    for (const text of ["[]", '{"settings":[]} trailing']) {
      await expect(
        parseBackupPreviewFile(streamedFile(text, 2)),
      ).rejects.toThrow("Invalid backup file");
    }
  });
});
