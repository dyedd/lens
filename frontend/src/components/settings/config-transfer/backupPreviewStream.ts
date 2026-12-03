import { JSONParser, TokenType } from "@streamparser/json";
import type { ConfigBackupPreview } from "./backupPreview";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export async function parseBackupPreviewFile(
  file: File,
): Promise<ConfigBackupPreview> {
  const counts: ConfigBackupPreview["counts"] = {
    settings: 0,
    sites: 0,
    groups: 0,
    model_prices: 0,
    cronjobs: 0,
    stats: 0,
    gateway_api_keys: 0,
    request_logs: 0,
  };
  let exportedAt = "";
  let lensVersion = "";
  let includeRequestLogs = false;
  let includeGatewayApiKeys = false;
  let rootStarted = false;
  const parser = new JSONParser({
    paths: [
      "$.exported_at",
      "$.lens_version",
      "$.include_request_logs",
      "$.include_gateway_api_keys",
      "$.settings.*",
      "$.sites.*",
      "$.groups.*",
      "$.model_prices.*",
      "$.cronjobs.*",
      "$.gateway_api_keys.*",
      "$.request_logs.*",
      "$.stats.imported_total",
      "$.stats.imported_daily.*",
      "$.stats.request_daily.*",
      "$.stats.model_daily.*",
      "$.stats.attribution_hourly.*",
    ],
    keepStack: false,
    stringBufferSize: 65_536,
    numberBufferSize: 65_536,
  });
  parser.onToken = ({ token }) => {
    if (!rootStarted) {
      rootStarted = true;
      if (token !== TokenType.LEFT_BRACE) {
        throw new Error("Invalid backup file");
      }
    }
  };
  parser.onValue = ({ key, value, stack }) => {
    if (stack.length === 1) {
      if (key === "exported_at")
        exportedAt = typeof value === "string" ? value : "";
      if (key === "lens_version")
        lensVersion = typeof value === "string" ? value : "";
      if (key === "include_request_logs") includeRequestLogs = value === true;
      if (key === "include_gateway_api_keys")
        includeGatewayApiKeys = value === true;
      return;
    }
    if (stack.length === 2 && typeof key === "number") {
      const collection = stack[1].key;
      if (typeof collection === "string" && Object.hasOwn(counts, collection)) {
        counts[collection as keyof typeof counts] += 1;
      }
      return;
    }
    if (
      stack.length === 3 &&
      stack[1].key === "stats" &&
      typeof key === "number"
    ) {
      counts.stats += 1;
      return;
    }
    if (
      stack.length === 2 &&
      stack[1].key === "stats" &&
      key === "imported_total"
    ) {
      counts.stats += Number(isRecord(value));
    }
  };

  const reader = file.stream().getReader();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      try {
        parser.write(value);
      } catch (error) {
        throw new Error("Invalid backup file", { cause: error });
      }
    }
    try {
      if (!parser.isEnded) parser.end();
    } catch (error) {
      throw new Error("Invalid backup file", { cause: error });
    }
    if (!rootStarted) throw new Error("Invalid backup file");
    return {
      exported_at: exportedAt,
      lens_version: lensVersion,
      include_request_logs: includeRequestLogs,
      include_gateway_api_keys: includeGatewayApiKeys,
      counts,
    };
  } finally {
    reader.releaseLock();
  }
}
