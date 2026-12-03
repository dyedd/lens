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

function knownErrorMessage(value: JsonValue): string | null {
  if (typeof value === "string") return value;
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const container =
    typeof value.error === "object" &&
    value.error !== null &&
    !Array.isArray(value.error)
      ? value.error
      : value;
  for (const key of ["message", "msg", "detail", "error"]) {
    const candidate = container[key];
    if (typeof candidate === "string" && candidate.trim()) {
      return candidate.trim();
    }
  }
  return null;
}

/** Parse a payload as JSON, tolerating a text prefix before the object. */
function parseErrorJson(raw: string): JsonValue | null {
  const direct = tryParseJsonValue(raw);
  if (direct !== null) return direct;
  const jsonStart = raw.indexOf("{");
  if (jsonStart > 0) return tryParseJsonValue(raw.slice(jsonStart));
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

  for (let i = 0; i < raw.length; i += 1) {
    const char = raw[i];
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
  const known = knownErrorMessage(parsed);
  const rawDisplay = formatErrorDisplayValue(body, parsed);
  const firstLine =
    rawDisplay
      .split("\n")
      .map((line) => line.trim())
      .find(Boolean) || rawDisplay;
  const summary = known ?? firstLine;
  const hasRawDetail =
    Boolean(rawDisplay) &&
    rawDisplay !== summary &&
    (parsed !== null || rawDisplay.includes("\n"));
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
  const parsed = parseErrorJson(raw);
  const known = knownErrorMessage(parsed);
  if (known) return known;
  if (parsed === null) {
    const { body, note } = splitTrailingCooldownNote(raw);
    if (note) {
      const bodyDetail = parseErrorDetail(body);
      return `${bodyDetail.summary} (${note})`;
    }
  }
  const display = formatErrorDisplayValue(raw, parsed);
  if (!display) return null;
  if (!display.includes("\n")) return display;
  return (
    display
      .split("\n")
      .map((line) => line.trim())
      .find(Boolean) || display
  );
}

export function formatErrorDisplay(value: string | null | undefined) {
  const raw = value?.trim();
  if (!raw) return null;
  return formatErrorDisplayValue(raw, parseErrorJson(raw));
}

function formatErrorDisplayValue(raw: string, parsed: JsonValue | null) {
  if (parsed !== null) return JSON.stringify(parsed, null, 2);
  if (/<!doctype html|<html|<head|<body|<title/i.test(raw)) {
    return formatHtmlErrorContent(raw);
  }
  return raw;
}
