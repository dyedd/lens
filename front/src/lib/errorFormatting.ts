export type JsonValue =
  | null
  | boolean
  | number
  | string
  | JsonValue[]
  | { [key: string]: JsonValue };

export function tryParseJsonValue(value: string) {
  try {
    return JSON.parse(value) as JsonValue;
  } catch {
    return null;
  }
}

const HTML_ERROR_PATTERN =
  /<!doctype\s+html|<html[\s>]|<head[\s>]|<body[\s>]|<title[\s>]|<h1[\s>]/i;

export function formatHtmlErrorContent(value: string) {
  return value
    .replace(/>\s*</g, ">\n<")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(
      /<\/(p|div|section|article|header|footer|main|h1|h2|h3|h4|h5|h6|li|ul|ol|pre|code)>/gi,
      "$&\n",
    )
    .trim();
}

function isJsonRecord(value: JsonValue): value is { [key: string]: JsonValue } {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function truncateText(text: string, maxLength = 200) {
  if (text.length <= maxLength) return text;
  return `${text.slice(0, maxLength - 3).trimEnd()}...`;
}

function decodeHtmlEntities(value: string) {
  const named: Record<string, string> = {
    amp: "&",
    lt: "<",
    gt: ">",
    quot: '"',
    apos: "'",
    nbsp: " ",
  };
  return value.replace(
    /&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi,
    (match, entity: string) => {
      const lower = entity.toLowerCase();
      if (lower in named) return named[lower];
      const codePoint = lower.startsWith("#x")
        ? Number.parseInt(lower.slice(2), 16)
        : Number.parseInt(lower.slice(1), 10);
      if (
        Number.isFinite(codePoint) &&
        codePoint > 0 &&
        codePoint <= 0x10ffff
      ) {
        return String.fromCodePoint(codePoint);
      }
      return match;
    },
  );
}

function stripHtmlTags(value: string) {
  return decodeHtmlEntities(
    value
      .replace(/<!--[\s\S]*?-->/g, " ")
      .replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, " ")
      .replace(/<[^>]+>/g, " "),
  )
    .replace(/\s+/g, " ")
    .trim();
}

function summarizeHtmlError(raw: string): string {
  const titleMatch = raw.match(/<title\b[^>]*>([\s\S]*?)<\/title>/i);
  const headingMatch = raw.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/i);
  const title = titleMatch ? stripHtmlTags(titleMatch[1]) : "";
  const heading = headingMatch ? stripHtmlTags(headingMatch[1]) : "";
  if (title && heading) {
    const titleLower = title.toLowerCase();
    const headingLower = heading.toLowerCase();
    if (titleLower.includes(headingLower)) return truncateText(title);
    if (headingLower.includes(titleLower)) return truncateText(heading);
    if (/^(error|untitled|document)$/i.test(title)) {
      return truncateText(heading);
    }
    return truncateText(title);
  }
  if (title) return truncateText(title);
  if (heading) return truncateText(heading);
  const bodyMatch = raw.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  const bodySource = bodyMatch
    ? bodyMatch[1]
    : raw.replace(/<head\b[^>]*>[\s\S]*?<\/head>/gi, " ");
  const text = stripHtmlTags(bodySource);
  return text ? truncateText(text) : "HTML error response";
}

function formatValidationEntry(item: JsonValue): string | null {
  if (!isJsonRecord(item)) return null;
  if (typeof item.msg !== "string" || !item.msg.trim()) return null;
  const message = item.msg.trim();
  if (Array.isArray(item.loc) && item.loc.length > 0) {
    const location = item.loc
      .filter((part) => typeof part === "string" || typeof part === "number")
      .map(String)
      .join(".");
    if (location) return `${location}: ${message}`;
  }
  return message;
}

function formatCompactRecordEntries(record: {
  [key: string]: JsonValue;
}): string | null {
  const pairs: string[] = [];
  for (const [key, val] of Object.entries(record)) {
    if (
      typeof val === "string" ||
      typeof val === "number" ||
      typeof val === "boolean"
    ) {
      const text = typeof val === "string" ? val.trim() : String(val);
      if (text) pairs.push(`${key}: ${truncateText(text, 80)}`);
    }
    if (pairs.length >= 3) break;
  }
  return pairs.length > 0 ? pairs.join(", ") : null;
}

function summarizeJsonError(value: JsonValue): string | null {
  if (typeof value === "string") return value.trim() || null;
  if (value === null) return null;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    const items = value
      .map((item) => formatValidationEntry(item) ?? summarizeJsonError(item))
      .filter((item): item is string => Boolean(item));
    if (items.length > 0) {
      const head = items.slice(0, 2).join("; ");
      return truncateText(
        items.length > 2 ? `${head}; +${items.length - 2}` : head,
      );
    }
    return truncateText(JSON.stringify(value), 160);
  }
  const container = isJsonRecord(value.error) ? value.error : value;
  const searchContainers = container === value ? [value] : [container, value];
  for (const target of searchContainers) {
    for (const key of [
      "message",
      "msg",
      "detail",
      "reason",
      "error_description",
      "error",
      "title",
      "errors",
    ]) {
      const candidate = target[key];
      if (candidate === undefined || candidate === value) continue;
      const extracted = summarizeJsonError(candidate);
      if (extracted) return truncateText(extracted);
    }
  }
  for (const target of searchContainers) {
    const compact = formatCompactRecordEntries(target);
    if (compact) return truncateText(compact);
  }
  return truncateText(JSON.stringify(value), 160);
}

/** Parse a payload as JSON, tolerating a text prefix before the payload. */
function parseErrorJson(raw: string): JsonValue | null {
  const direct = tryParseJsonValue(raw);
  if (direct !== null) return direct;
  const starts = [raw.indexOf("{"), raw.indexOf("[")]
    .filter((index) => index > 0)
    .sort((a, b) => a - b);
  for (const start of starts) {
    const parsed = tryParseJsonValue(raw.slice(start));
    if (parsed !== null) return parsed;
  }
  return null;
}

function splitTrailingCooldownNote(raw: string): {
  body: string;
  note: string | null;
} {
  const match = raw.match(/^(.*?)\s+\(([a-z_]+,\s*\d+s\s+left)\)$/i);
  if (!match) return { body: raw, note: null };
  const body = match[1].trim();
  const note = match[2].trim();
  if (!body) return { body: raw, note: null };
  return { body, note };
}

function splitTopLevelSemicolons(raw: string): string[] {
  const parts: string[] = [];
  let start = 0;
  let depth = 0;
  let inString = false;
  let escaped = false;
  let inHtml = false;

  for (let i = 0; i < raw.length; i += 1) {
    const char = raw[i];
    if (!inHtml && char === "<") {
      const slice = raw.slice(i, i + 16).toLowerCase();
      if (slice.startsWith("<!doctype") || slice.startsWith("<html")) {
        inHtml = true;
      }
    }
    if (inHtml) {
      if (
        char === ">" &&
        raw.slice(Math.max(start, i - 6), i + 1).toLowerCase() === "</html>"
      ) {
        inHtml = false;
      }
      continue;
    }
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (char === "\\") {
        escaped = true;
      } else if (char === '"') {
        inString = false;
      }
      continue;
    }
    if (char === '"') {
      inString = true;
    } else if (char === "{" || char === "[") {
      depth += 1;
    } else if ((char === "}" || char === "]") && depth > 0) {
      depth -= 1;
    } else if (char === ";" && depth === 0) {
      const lookback = raw.slice(Math.max(start, i - 12), i + 1);
      if (/&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]+);$/i.test(lookback)) {
        continue;
      }
      const part = raw.slice(start, i).trim();
      if (part) parts.push(part);
      start = i + 1;
    }
  }

  const tail = raw.slice(start).trim();
  if (tail) parts.push(tail);
  return parts;
}

function splitChannelPrefix(segment: string): {
  channel: string | null;
  body: string;
} {
  if (
    segment.startsWith("{") ||
    segment.startsWith("[") ||
    segment.startsWith("<") ||
    /^https?:\/\//i.test(segment)
  ) {
    return { channel: null, body: segment };
  }
  const separator = segment.indexOf(": ");
  if (separator <= 0) return { channel: null, body: segment };
  const prefix = segment.slice(0, separator).trim();
  const body = segment.slice(separator + 2).trim();
  if (!prefix || !body || /[{[\]<>"]/.test(prefix)) {
    return { channel: null, body: segment };
  }
  return { channel: prefix, body };
}

export type ParsedErrorDetail = {
  summary: string;
  cooldownNote: string | null;
  rawDisplay: string;
  hasRawDetail: boolean;
};

export function parseErrorDetail(rawValue: string): ParsedErrorDetail {
  const raw = rawValue.trim();
  const { body, note } = splitTrailingCooldownNote(raw);
  const parsed = parseErrorJson(body);
  const isHtml = parsed === null && HTML_ERROR_PATTERN.test(body);
  const rawDisplay = formatErrorDisplayValue(body, parsed, isHtml);
  const firstLine =
    rawDisplay
      .split("\n")
      .map((line) => line.trim())
      .find(Boolean) || rawDisplay;
  const summary =
    (parsed !== null ? summarizeJsonError(parsed) : null) ??
    (isHtml ? summarizeHtmlError(body) : null) ??
    firstLine;
  const hasRawDetail =
    Boolean(rawDisplay) &&
    rawDisplay !== summary &&
    (parsed !== null || isHtml || rawDisplay.includes("\n"));
  return {
    summary,
    cooldownNote: note,
    rawDisplay,
    hasRawDetail,
  };
}

export type ParsedErrorSegment = {
  channel: string | null;
  detail: ParsedErrorDetail;
};

export function parseAggregatedErrorSegments(
  value: string | null | undefined,
): ParsedErrorSegment[] {
  const raw = value?.trim();
  if (!raw) return [];
  const segments = splitTopLevelSemicolons(raw);
  return segments.map((segment) => {
    const split = splitChannelPrefix(segment);
    const useChannel =
      segments.length > 1 ||
      (split.channel !== null && /^[{[<]/.test(split.body));
    return {
      channel: useChannel ? split.channel : null,
      detail: parseErrorDetail(useChannel ? split.body : segment),
    };
  });
}

export function formatErrorSummary(value: string | null | undefined) {
  const raw = value?.trim();
  if (!raw) return null;
  const segments = splitTopLevelSemicolons(raw);
  if (segments.length > 1) {
    return segments
      .map((segment) => {
        const { channel, body } = splitChannelPrefix(segment);
        const detail = parseErrorDetail(body);
        const text = detail.cooldownNote
          ? `${detail.summary} (${detail.cooldownNote})`
          : detail.summary;
        return channel ? `${channel}: ${text}` : text;
      })
      .join("\n");
  }
  const detail = parseErrorDetail(raw);
  if (!detail.summary) return null;
  return detail.cooldownNote
    ? `${detail.summary} (${detail.cooldownNote})`
    : detail.summary;
}

export function formatErrorDisplay(value: string | null | undefined) {
  const raw = value?.trim();
  if (!raw) return null;
  const parsed = parseErrorJson(raw);
  return formatErrorDisplayValue(
    raw,
    parsed,
    parsed === null && HTML_ERROR_PATTERN.test(raw),
  );
}

function formatErrorDisplayValue(
  raw: string,
  parsed: JsonValue | null,
  isHtml: boolean,
) {
  if (parsed !== null) return JSON.stringify(parsed, null, 2);
  if (isHtml) {
    return formatHtmlErrorContent(raw);
  }
  return raw;
}
