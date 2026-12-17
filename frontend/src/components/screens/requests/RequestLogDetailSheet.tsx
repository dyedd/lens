import { AlertCircle, ArrowRight, Terminal } from "lucide-react";
import { type ReactNode, useState } from "react";
import { toast } from "sonner";
import { Alert, AlertDescription } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/Sheet";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/Tabs";
import type {
  RequestLogAttempt,
  RequestLogDetail,
  RequestLogItem,
} from "@/lib/api/requests";
import { cn } from "@/lib/classNames";
import { formatLogDateTime } from "@/lib/datetime";
import type { Locale } from "@/lib/I18nContext";
import { titleForLocale } from "@/lib/I18nContext";
import { formatJson } from "@/lib/jsonFormatting";
import { protocolLabel } from "@/lib/protocols";
import { formatUserAgentDisplay } from "./requestUserAgent";
import {
  formatCacheHitRate,
  formatChannelCredentialLabel,
  formatCount,
  formatErrorSummary,
  formatGatewayKeyLabel,
  formatInternalCredentialLabel,
  formatMoney,
  formatMs,
  formatOutputTps,
  getDistinctUpstreamModelName,
  getRequestModelDisplayName,
  parseAggregatedErrorSegments,
  parseErrorDetail,
  privacyActionLabel,
  privacyOutcomeLabel,
  privacyPlaceholderKindLabel,
} from "./requestView";

function generateCurl(
  record: RequestLogItem | RequestLogDetail,
  requestContent?: string | null,
): string {
  const origin =
    typeof window !== "undefined"
      ? window.location.origin
      : "http://localhost:3000";
  const model = record.requested_group_name || "MODEL";
  let path = "/v1/chat/completions";
  if (record.protocol === "anthropic") {
    path = "/v1/messages";
  } else if (record.protocol === "openai_responses") {
    path = "/v1/responses";
  } else if (record.protocol === "openai_embedding") {
    path = "/v1/embeddings";
  } else if (record.protocol === "openai_image") {
    path = "/v1/images/generations";
  } else if (record.protocol === "rerank") {
    path = "/v1/rerank";
  } else if (record.protocol === "gemini") {
    path = `/v1beta/models/${encodeURIComponent(model)}:${record.is_stream ? "streamGenerateContent?alt=sse" : "generateContent"}`;
  }

  const headers = [
    '  -H "Content-Type: application/json"',
    record.protocol === "gemini"
      ? '  -H "x-goog-api-key: sk-lens-YOUR_API_KEY"'
      : '  -H "Authorization: Bearer sk-lens-YOUR_API_KEY"',
  ];
  if (record.protocol === "anthropic") {
    headers.push('  -H "anthropic-version: 2023-06-01"');
  }

  const messages = [{ role: "user", content: "Hello" }];
  const fallbackPayload = {
    openai_chat: { model, messages },
    openai_responses: { model, input: "Hello" },
    openai_embedding: { model, input: "Hello" },
    openai_image: { model, prompt: "Hello" },
    rerank: { model, query: "Hello", documents: ["Hello"] },
    anthropic: { model, messages, max_tokens: 1024 },
    gemini: { contents: [{ role: "user", parts: [{ text: "Hello" }] }] },
  }[record.protocol];
  const fallbackBody = JSON.stringify(
    {
      ...fallbackPayload,
      ...(record.is_stream && record.protocol !== "gemini"
        ? { stream: true }
        : {}),
    },
    null,
    2,
  );
  const body = requestContent?.trim() || fallbackBody;
  const bodyStr = `  -d '${body.replace(/'/g, "'\\''")}'`;

  return `curl -X POST "${origin}${path}" \\\n${headers.join(" \\\n")} \\\n${bodyStr}`;
}

function DetailRow({
  label,
  value,
  mono = false,
}: {
  label: string;
  value: ReactNode;
  mono?: boolean;
}) {
  return (
    <div className="grid grid-cols-[112px_minmax(0,1fr)] gap-field border-b border-border/50 py-field last:border-b-0">
      <p className="text-xs text-muted-foreground">{label}</p>
      <div
        className={cn(
          "min-w-0 break-words text-xs leading-5 text-foreground/86 tabular-nums",
          mono && "font-mono",
        )}
      >
        {value ?? "-"}
      </div>
    </div>
  );
}

function DetailBlock({
  title,
  children,
}: {
  title?: string;
  children: ReactNode;
}) {
  return (
    <section className={title ? "space-y-control" : undefined}>
      {title ? (
        <h4 className="text-xs font-medium text-muted-foreground">{title}</h4>
      ) : null}
      <div>{children}</div>
    </section>
  );
}

/** Cooldown skip: routing rejected the target without an upstream call. */
function isCooldownSkip(attempt: RequestLogAttempt) {
  return (
    attempt.upstream_started !== true &&
    !attempt.success &&
    attempt.status_code === 503 &&
    attempt.duration_ms === 0
  );
}

function attemptResultLabel(
  attempt: RequestLogAttempt,
  locale: Locale,
  active: boolean,
) {
  if (active) return titleForLocale(locale, "进行中", "In progress");
  if (attempt.success) return titleForLocale(locale, "成功", "Success");
  if (attempt.status_code === 499)
    return titleForLocale(locale, "已取消", "Cancelled");
  if (isCooldownSkip(attempt)) {
    return titleForLocale(locale, "跳过", "Skipped");
  }
  return titleForLocale(locale, "失败", "Failed");
}

function AttemptErrorValue({
  message,
  locale,
}: {
  message: string;
  locale: Locale;
}) {
  const [showRaw, setShowRaw] = useState(false);
  const parsed = parseErrorDetail(message);
  return (
    <div className="space-y-control">
      <div className="flex flex-wrap items-baseline justify-between gap-control">
        <span className="break-words text-foreground/90">{parsed.summary}</span>
        {parsed.cooldownNote || parsed.hasRawDetail ? (
          <div className="flex items-center gap-control">
            {parsed.cooldownNote ? (
              <Badge
                variant="secondary"
                className="h-5 bg-muted/50 px-control font-mono text-[11px] font-normal"
              >
                {parsed.cooldownNote}
              </Badge>
            ) : null}
            {parsed.hasRawDetail ? (
              <Button
                type="button"
                variant="ghost"
                size="xs"
                onClick={() => setShowRaw((prev) => !prev)}
                className="h-5 px-control text-[11px] font-normal text-muted-foreground"
              >
                {showRaw
                  ? titleForLocale(locale, "收起原文", "Hide raw")
                  : titleForLocale(locale, "原文", "Raw")}
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      {showRaw && parsed.hasRawDetail ? (
        <pre className="max-h-40 overflow-auto rounded-md bg-muted/45 p-control font-mono text-[11px] leading-4 text-foreground/80">
          <code>{parsed.rawDisplay}</code>
        </pre>
      ) : null}
    </div>
  );
}

type FailureSummaryEntry = {
  key: string;
  channel: string | null;
  statusCode: number | null;
  skipped: boolean;
  summary: string;
  cooldownNote: string | null;
  rawDisplay: string;
  hasRawDetail: boolean;
};

function buildFailureSummaryEntries(
  record: RequestLogItem | RequestLogDetail,
  detail: RequestLogDetail | undefined,
  locale: Locale,
): FailureSummaryEntry[] {
  const attempts = detail?.attempts ?? [];
  const failedAttempts = attempts.filter(
    (attempt) =>
      !attempt.success &&
      (Boolean(attempt.error_message?.trim()) || attempt.status_code != null),
  );
  if (failedAttempts.length > 0) {
    const entries: FailureSummaryEntry[] = [];
    const seen = new Set<string>();
    for (const attempt of failedAttempts) {
      const skipped = isCooldownSkip(attempt);
      const rawMessage = attempt.error_message?.trim() ?? "";
      const dedupeKey = `${attempt.channel_id}|${attempt.credential_id ?? ""}|${attempt.model_name ?? ""}|${attempt.status_code ?? ""}|${skipped ? "1" : "0"}|${rawMessage}`;
      if (seen.has(dedupeKey)) continue;
      seen.add(dedupeKey);
      const parsed = rawMessage ? parseErrorDetail(rawMessage) : null;
      entries.push({
        key: `${dedupeKey}-${entries.length}`,
        channel: attempt.channel_name.trim() || attempt.channel_id,
        statusCode: attempt.status_code ?? null,
        skipped,
        summary:
          parsed?.summary ||
          (attempt.status_code != null
            ? `HTTP ${attempt.status_code}`
            : titleForLocale(locale, "请求失败", "Request failed")),
        cooldownNote: parsed?.cooldownNote ?? null,
        rawDisplay: parsed?.rawDisplay ?? "",
        hasRawDetail: parsed?.hasRawDetail ?? false,
      });
    }
    return entries;
  }

  return parseAggregatedErrorSegments(record.error_message).map(
    (segment, index) => ({
      key: `${segment.channel ?? "error"}-${index}`,
      channel: segment.channel,
      statusCode: null,
      skipped: false,
      summary: segment.detail.summary,
      cooldownNote: segment.detail.cooldownNote,
      rawDisplay: segment.detail.rawDisplay,
      hasRawDetail: segment.detail.hasRawDetail,
    }),
  );
}

function FailureSummaryBlock({
  record,
  detail,
  locale,
  onOpenRouting,
}: {
  record: RequestLogItem | RequestLogDetail;
  detail: RequestLogDetail | undefined;
  locale: Locale;
  onOpenRouting: () => void;
}) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const entries = buildFailureSummaryEntries(record, detail, locale);
  if (entries.length === 0) return null;

  const attemptCount = detail?.attempts.length ?? record.attempt_count;

  return (
    <section className="space-y-field rounded-xl bg-muted/45 p-section">
      <div className="flex items-center justify-between gap-field">
        <div className="flex items-center gap-control text-xs font-medium text-foreground">
          <AlertCircle className="size-3.5 shrink-0 text-destructive" />
          <span>{titleForLocale(locale, "失败原因", "Failure summary")}</span>
          {attemptCount > 1 ? (
            <span className="font-normal text-muted-foreground tabular-nums">
              ·{" "}
              {titleForLocale(
                locale,
                `${attemptCount} 次尝试`,
                `${attemptCount} attempts`,
              )}
            </span>
          ) : null}
        </div>
        {detail?.attempts.length ? (
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={onOpenRouting}
            className="-mr-control h-6 gap-relationship px-control font-normal text-muted-foreground"
          >
            <span>
              {titleForLocale(locale, "查看路由与尝试", "View attempts")}
            </span>
            <ArrowRight className="size-3!" />
          </Button>
        ) : null}
      </div>

      <div className="divide-y divide-border/50">
        {entries.map((entry) => {
          const canToggleRaw = entry.hasRawDetail;
          const isExpanded = expandedKey === entry.key;
          return (
            <div
              key={entry.key}
              className="space-y-relationship py-control first:pt-0 last:pb-0"
            >
              {entry.channel ||
              entry.statusCode != null ||
              entry.cooldownNote ||
              canToggleRaw ? (
                <div className="flex flex-wrap items-center justify-between gap-control">
                  <div className="flex flex-wrap items-center gap-control">
                    {entry.channel ? (
                      <span className="text-xs font-medium text-foreground">
                        {entry.channel}
                      </span>
                    ) : null}
                    {entry.skipped ? (
                      <Badge
                        variant="secondary"
                        className="h-5 bg-muted/50 px-control text-[11px] font-normal"
                      >
                        {titleForLocale(locale, "冷却跳过", "Skipped")}
                      </Badge>
                    ) : entry.statusCode != null ? (
                      <Badge
                        variant="destructive"
                        className="h-5 border-destructive/40 bg-card px-control font-mono text-[11px] font-normal tabular-nums"
                      >
                        {entry.statusCode}
                      </Badge>
                    ) : null}
                    {entry.cooldownNote ? (
                      <Badge
                        variant="secondary"
                        className="h-5 bg-muted/50 px-control font-mono text-[11px] font-normal"
                      >
                        {entry.cooldownNote}
                      </Badge>
                    ) : null}
                  </div>
                  {canToggleRaw ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      onClick={() =>
                        setExpandedKey(isExpanded ? null : entry.key)
                      }
                      className="h-5 px-control text-[11px] font-normal text-muted-foreground"
                    >
                      {isExpanded
                        ? titleForLocale(locale, "收起原文", "Hide raw")
                        : titleForLocale(locale, "原文", "Raw")}
                    </Button>
                  ) : null}
                </div>
              ) : null}
              <p className="break-words text-xs leading-5 text-foreground/85">
                {entry.summary}
              </p>
              {isExpanded && entry.hasRawDetail ? (
                <pre className="max-h-40 overflow-auto rounded-md bg-background/70 p-control font-mono text-[11px] leading-4 text-foreground/80">
                  <code>{entry.rawDisplay}</code>
                </pre>
              ) : null}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function AttemptGroup({
  attempt,
  index,
  locale,
  active,
}: {
  attempt: RequestLogAttempt;
  index: number;
  locale: Locale;
  active: boolean;
}) {
  const skipped = isCooldownSkip(attempt);
  const modelName = attempt.model_name?.trim();
  const modelDisplay = modelName
    ? [modelName, attempt.reasoning_effort].filter(Boolean).join(" ")
    : null;
  return (
    <div className="border-b border-border/50 last:border-b-0">
      <DetailRow
        label={titleForLocale(
          locale,
          `尝试 ${index + 1}`,
          `Attempt ${index + 1}`,
        )}
        value={attemptResultLabel(attempt, locale, active)}
      />
      {attempt.upstream_started !== null &&
      attempt.upstream_started !== undefined ? (
        <DetailRow
          label={titleForLocale(locale, "上游请求", "Upstream request")}
          value={
            attempt.upstream_started
              ? titleForLocale(locale, "已尝试发送", "Send attempted")
              : active
                ? titleForLocale(locale, "尚未发送", "Not sent yet")
                : titleForLocale(locale, "发送前终止", "Stopped before send")
          }
        />
      ) : null}
      <DetailRow
        label={titleForLocale(locale, "渠道", "Channel")}
        value={attempt.channel_name || "-"}
      />
      {attempt.channel_has_multiple_credentials ? (
        <DetailRow
          label={titleForLocale(locale, "渠道 API Key", "Channel API key")}
          value={formatInternalCredentialLabel(attempt, locale)}
        />
      ) : null}
      {modelDisplay ? (
        <DetailRow
          label={titleForLocale(locale, "模型", "Model")}
          value={modelDisplay}
          mono
        />
      ) : null}
      {!skipped &&
      attempt.status_code !== null &&
      attempt.status_code !== undefined ? (
        <DetailRow label="HTTP" value={attempt.status_code} mono />
      ) : null}
      {attempt.duration_ms > 0 ? (
        <DetailRow
          label={titleForLocale(locale, "耗时", "Latency")}
          value={formatMs(attempt.duration_ms)}
        />
      ) : null}
      {attempt.error_message?.trim() ? (
        <DetailRow
          label={titleForLocale(locale, "错误", "Error")}
          value={
            <AttemptErrorValue
              message={attempt.error_message.trim()}
              locale={locale}
            />
          }
        />
      ) : null}
    </div>
  );
}

function JsonSection({
  title,
  value,
  locale,
  loading = false,
}: {
  title: string;
  value: string;
  locale: Locale;
  loading?: boolean;
}) {
  const formatted = formatJson(value.trim()) ?? value.trim();
  const empty = !formatted;
  return (
    <section className="space-y-control">
      <div className="flex items-center justify-between gap-field px-relationship">
        <h4 className="text-xs font-medium text-foreground/88">{title}</h4>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-control text-xs shadow-none"
          disabled={loading || empty}
          onClick={() => void copyText(formatted, locale)}
        >
          JSON
        </Button>
      </div>
      {loading ? (
        <p className="rounded-md bg-muted/35 px-field py-region text-center text-xs leading-5 text-muted-foreground">
          {titleForLocale(locale, "正在加载...", "Loading...")}
        </p>
      ) : empty ? (
        <p className="rounded-md bg-muted/35 px-field py-control text-xs leading-5 text-muted-foreground">
          {titleForLocale(locale, "无内容", "No content")}
        </p>
      ) : (
        <pre className="max-h-[320px] overflow-auto rounded-md bg-muted/35 p-field text-xs leading-5 text-foreground/86">
          <code>{formatted}</code>
        </pre>
      )}
    </section>
  );
}

async function copyText(value: string, locale: Locale) {
  try {
    await navigator.clipboard.writeText(value);
    toast.success(titleForLocale(locale, "已复制", "Copied"));
  } catch {
    toast.error(titleForLocale(locale, "复制失败", "Failed to copy"));
  }
}

function statusLabel(
  status: RequestLogItem["lifecycle_status"],
  locale: Locale,
) {
  const labels: Record<RequestLogItem["lifecycle_status"], [string, string]> = {
    connecting: ["连接中", "Connecting"],
    streaming: ["响应中", "Streaming"],
    succeeded: ["成功", "Success"],
    failed: ["失败", "Failed"],
    cancelled: ["已取消", "Cancelled"],
  };
  return titleForLocale(locale, ...labels[status]);
}

export function RequestLogDetailSheet({
  item,
  detail,
  loading,
  error,
  locale,
  timeZone,
  relayLogBodyEnabled,
  onClose,
  onCloseAutoFocus,
  onCancel,
  isCancelling,
}: {
  item: RequestLogItem | null;
  detail: RequestLogDetail | undefined;
  loading: boolean;
  error: unknown;
  locale: Locale;
  timeZone: string;
  relayLogBodyEnabled: boolean;
  onClose: () => void;
  onCloseAutoFocus: (event: Event) => void;
  onCancel: (id: number) => void;
  isCancelling: boolean;
}) {
  const record = detail ?? item;
  const recordId = record?.id ?? null;
  const [tabState, setTabState] = useState<{
    id: number | null;
    tab: string;
  }>({ id: recordId, tab: "request" });
  const activeTab = tabState.id === recordId ? tabState.tab : "request";
  const setActiveTab = (tab: string) => setTabState({ id: recordId, tab });
  const modelName = record ? getRequestModelDisplayName(record) : "";
  const upstream = record ? getDistinctUpstreamModelName(record) : null;
  const time = record
    ? formatLogDateTime(record.created_at, locale, timeZone)
    : "";
  const userAgent = record?.user_agent
    ? formatUserAgentDisplay(record.user_agent, locale)
    : null;

  return (
    <Sheet
      open={Boolean(item) || loading}
      onOpenChange={(open) => !open && onClose()}
    >
      <SheetContent
        className="sm:max-w-[680px]"
        onCloseAutoFocus={onCloseAutoFocus}
      >
        <SheetHeader>
          <SheetTitle>
            {titleForLocale(locale, "请求日志详情", "Request log detail")}
          </SheetTitle>
          <SheetDescription className="truncate font-mono">
            {record
              ? `${modelName} · ${time}`
              : titleForLocale(locale, "加载中...", "Loading...")}
          </SheetDescription>
        </SheetHeader>

        <div className="min-h-0 flex-1 space-y-panel overflow-y-auto px-region py-panel">
          {error ? (
            <Alert variant="destructive">
              <AlertCircle />
              <AlertDescription className="text-xs">
                {(error instanceof Error
                  ? (formatErrorSummary(error.message) ?? error.message)
                  : null) ||
                  titleForLocale(
                    locale,
                    "无法读取日志详情",
                    "Unable to read log detail",
                  )}
              </AlertDescription>
            </Alert>
          ) : null}
          {!record && loading ? (
            <p className="text-xs text-muted-foreground">
              {titleForLocale(locale, "正在加载详情...", "Loading detail...")}
            </p>
          ) : null}
          {record ? (
            <>
              <div className="grid grid-cols-2 gap-field pb-relationship sm:grid-cols-3">
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "状态", "Status")}
                  </div>
                  <div className="mt-relationship truncate text-[13px] font-semibold text-card-foreground">
                    {statusLabel(record.lifecycle_status, locale)}
                    {record.lifecycle_status === "failed" &&
                    record.status_code !== null &&
                    record.status_code !== undefined
                      ? ` (${record.status_code})`
                      : ""}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "客户端协议", "Client protocol")}
                  </div>
                  <div className="mt-relationship break-words text-[13px] font-semibold leading-4 text-card-foreground">
                    {protocolLabel(record.protocol, locale)}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "渠道协议", "Channel protocol")}
                  </div>
                  <div className="mt-relationship break-words text-[13px] font-semibold leading-4 text-card-foreground">
                    {record.upstream_protocol
                      ? protocolLabel(record.upstream_protocol, locale)
                      : titleForLocale(locale, "未记录", "Not recorded")}
                    {record.upstream_protocol &&
                    record.upstream_protocol !== record.protocol ? (
                      <span className="ml-relationship inline-block rounded bg-muted px-relationship text-[10px] font-normal leading-4 text-muted-foreground">
                        {titleForLocale(locale, "已转换", "Converted")}
                      </span>
                    ) : null}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "请求模型", "Request model")}
                  </div>
                  <div className="mt-relationship truncate text-[13px] font-semibold text-card-foreground">
                    {record.requested_group_name || modelName}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "隐私处理", "Privacy")}
                  </div>
                  <div className="mt-relationship truncate text-[13px] font-semibold text-card-foreground">
                    {privacyOutcomeLabel(record, locale)}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "模式", "Mode")}
                  </div>
                  <div className="mt-relationship truncate text-[13px] font-semibold text-card-foreground">
                    {record.is_stream
                      ? titleForLocale(locale, "流式", "Stream")
                      : titleForLocale(locale, "非流式", "Non-stream")}
                  </div>
                </div>
              </div>
              <Tabs
                value={activeTab}
                onValueChange={setActiveTab}
                className="space-y-section"
              >
                <TabsList
                  aria-label={titleForLocale(
                    locale,
                    "请求日志详情",
                    "Request log details",
                  )}
                  className="w-full flex-nowrap justify-start overflow-x-auto sm:w-auto [&_[data-slot=tabs-trigger]]:flex-none"
                >
                  <TabsTrigger value="request">
                    {titleForLocale(locale, "请求摘要", "Request")}
                  </TabsTrigger>
                  <TabsTrigger value="routing">
                    {titleForLocale(locale, "路由与尝试", "Routing & attempts")}
                    {detail?.attempts.length
                      ? ` (${detail.attempts.length})`
                      : ""}
                  </TabsTrigger>
                  <TabsTrigger value="usage">
                    {titleForLocale(locale, "用量与费用", "Usage & cost")}
                  </TabsTrigger>
                  {relayLogBodyEnabled && (detail || (loading && !error)) ? (
                    <TabsTrigger value="payloads">
                      {titleForLocale(locale, "请求与响应体", "Payloads")}
                    </TabsTrigger>
                  ) : null}
                </TabsList>

                <TabsContent value="request" className="mt-0 space-y-section">
                  {detail &&
                  (detail.privacy_summary.length > 0 ||
                    detail.privacy_status === "blocked") ? (
                    <DetailBlock
                      title={
                        detail.privacy_summary.length ||
                        detail.privacy_status === "blocked"
                          ? titleForLocale(locale, "隐私处理", "Privacy")
                          : undefined
                      }
                    >
                      {detail.privacy_summary.length ? (
                        detail.privacy_summary.map((hit) => {
                          const entries = hit.items?.length
                            ? hit.items.map((entry) => ({
                                placeholder: entry.placeholder,
                                original: entry.original,
                              }))
                            : hit.placeholders.map((placeholder) => ({
                                placeholder,
                                original: null as string | null,
                              }));
                          return (
                            <DetailRow
                              key={hit.category}
                              label={
                                {
                                  secrets: titleForLocale(
                                    locale,
                                    "密钥与密码",
                                    "Secrets",
                                  ),
                                  personal: titleForLocale(
                                    locale,
                                    "个人信息",
                                    "Personal data",
                                  ),
                                  custom: titleForLocale(
                                    locale,
                                    "自定义",
                                    "Custom",
                                  ),
                                }[hit.category]
                              }
                              value={
                                <div>
                                  <span>
                                    {hit.count}{" "}
                                    {titleForLocale(locale, "项", "items")} ·{" "}
                                    {privacyActionLabel(hit.action, locale)}
                                  </span>
                                  {entries.length ? (
                                    <div className="mt-control max-h-56 space-y-relationship overflow-y-auto">
                                      {entries.map((entry) => {
                                        const kindLabel =
                                          privacyPlaceholderKindLabel(
                                            entry.placeholder,
                                            locale,
                                          );
                                        return (
                                          <div
                                            key={entry.placeholder}
                                            className="flex flex-wrap items-baseline gap-x-control gap-y-relationship rounded-md bg-muted/40 px-control py-relationship text-[11px] leading-4"
                                          >
                                            {kindLabel ? (
                                              <span className="shrink-0 text-muted-foreground">
                                                {kindLabel}
                                              </span>
                                            ) : null}
                                            {entry.original !== null ? (
                                              <>
                                                <span className="font-mono break-all whitespace-pre-wrap text-foreground">
                                                  {entry.original}
                                                </span>
                                                {hit.action === "mask" ? (
                                                  <span className="font-mono text-muted-foreground">
                                                    → {entry.placeholder}
                                                  </span>
                                                ) : null}
                                              </>
                                            ) : (
                                              <span className="font-mono text-foreground/86">
                                                {entry.placeholder}
                                              </span>
                                            )}
                                          </div>
                                        );
                                      })}
                                    </div>
                                  ) : null}
                                </div>
                              }
                            />
                          );
                        })
                      ) : (
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            detail.privacy_status === "blocked"
                              ? "状态"
                              : "隐私处理",
                            detail.privacy_status === "blocked"
                              ? "Status"
                              : "Privacy",
                          )}
                          value={privacyOutcomeLabel(detail, locale)}
                        />
                      )}
                      {detail.privacy_status === "blocked" &&
                      detail.attempts.every(
                        (attempt) => attempt.upstream_started === false,
                      ) ? (
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "上游发送",
                            "Upstream send",
                          )}
                          value={titleForLocale(locale, "未发送", "Not sent")}
                        />
                      ) : detail.privacy_status === "blocked" &&
                        detail.attempts.some(
                          (attempt) => attempt.upstream_started === true,
                        ) ? (
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "上游发送",
                            "Upstream send",
                          )}
                          value={titleForLocale(
                            locale,
                            "拦截前已有发送尝试",
                            "Send attempts occurred before the block",
                          )}
                        />
                      ) : null}
                    </DetailBlock>
                  ) : null}
                  <DetailBlock>
                    <DetailRow
                      label={titleForLocale(locale, "请求 ID", "Request ID")}
                      value={record.id}
                      mono
                    />
                    <DetailRow
                      label={titleForLocale(locale, "User-Agent", "User-Agent")}
                      value={
                        userAgent ? (
                          <div className="grid gap-px">
                            <span>{userAgent.client}</span>
                            {userAgent.platform ? (
                              <span className="text-muted-foreground">
                                {userAgent.platform}
                              </span>
                            ) : null}
                          </div>
                        ) : (
                          "-"
                        )
                      }
                    />
                    <DetailRow
                      label={titleForLocale(locale, "模式", "Mode")}
                      value={
                        record.is_stream
                          ? titleForLocale(locale, "流式", "Stream")
                          : titleForLocale(locale, "非流式", "Non-stream")
                      }
                    />
                  </DetailBlock>
                  <FailureSummaryBlock
                    key={record.id}
                    record={record}
                    detail={detail}
                    locale={locale}
                    onOpenRouting={() => setActiveTab("routing")}
                  />
                </TabsContent>

                <TabsContent value="routing" className="mt-0 space-y-section">
                  <DetailBlock
                    title={titleForLocale(locale, "模型路由", "Routing")}
                  >
                    <DetailRow
                      label={titleForLocale(
                        locale,
                        "执行模型组",
                        "Resolved group",
                      )}
                      value={record.resolved_group_name || modelName}
                      mono
                    />
                    <DetailRow
                      label={titleForLocale(
                        locale,
                        "上游模型",
                        "Upstream model",
                      )}
                      value={upstream || record.upstream_model_name || "-"}
                      mono
                    />
                    <DetailRow
                      label={titleForLocale(locale, "渠道", "Channel")}
                      value={formatChannelCredentialLabel(record, locale)}
                    />
                    {record.channel_has_multiple_credentials ? (
                      <DetailRow
                        label={titleForLocale(
                          locale,
                          "渠道 API Key",
                          "Channel API key",
                        )}
                        value={formatInternalCredentialLabel(record, locale)}
                      />
                    ) : null}
                    {record.gateway_key_id ? (
                      <DetailRow
                        label={titleForLocale(
                          locale,
                          "请求密钥",
                          "Request key",
                        )}
                        value={formatGatewayKeyLabel(record, locale)}
                      />
                    ) : null}
                    <DetailRow
                      label={titleForLocale(
                        locale,
                        "客户端协议",
                        "Client protocol",
                      )}
                      value={protocolLabel(record.protocol, locale)}
                    />
                    <DetailRow
                      label={titleForLocale(
                        locale,
                        "渠道协议",
                        "Channel protocol",
                      )}
                      value={
                        record.upstream_protocol
                          ? `${protocolLabel(record.upstream_protocol, locale)}${record.upstream_protocol !== record.protocol ? ` (${titleForLocale(locale, "已转换", "Converted")})` : ""}`
                          : titleForLocale(locale, "未记录", "Not recorded")
                      }
                    />
                    {record.rate_multiplier === null ? null : (
                      <DetailRow
                        label={titleForLocale(locale, "倍率", "Rate")}
                        value={`${record.rate_multiplier}x`}
                      />
                    )}
                  </DetailBlock>

                  {detail?.attempts.length ? (
                    <DetailBlock
                      title={titleForLocale(
                        locale,
                        "上游尝试",
                        "Upstream attempts",
                      )}
                    >
                      {detail.attempts.map((attempt, index) => (
                        <AttemptGroup
                          key={`${record.id}-${attempt.channel_id}-${index}`}
                          attempt={attempt}
                          index={index}
                          locale={locale}
                          active={
                            index === detail.attempts.length - 1 &&
                            !attempt.error_message &&
                            ((record.lifecycle_status === "connecting" &&
                              attempt.status_code == null) ||
                              record.lifecycle_status === "streaming")
                          }
                        />
                      ))}
                    </DetailBlock>
                  ) : null}
                </TabsContent>

                <TabsContent value="usage" className="mt-0 space-y-section">
                  <DetailBlock
                    title={titleForLocale(locale, "耗时", "Latency")}
                  >
                    <DetailRow
                      label={titleForLocale(locale, "首字", "First token")}
                      value={
                        record.billing_mode === "non_tokens"
                          ? "-"
                          : formatMs(record.first_token_latency_ms)
                      }
                    />
                    <DetailRow
                      label={titleForLocale(locale, "总耗时", "Total")}
                      value={formatMs(record.latency_ms)}
                    />
                    <DetailRow
                      label={titleForLocale(locale, "输出 TPS", "Output TPS")}
                      value={formatOutputTps(record, record.latency_ms)}
                    />
                  </DetailBlock>
                  <DetailBlock
                    title={titleForLocale(locale, "用量计费", "Usage & cost")}
                  >
                    <DetailRow
                      label={titleForLocale(locale, "费用", "Cost")}
                      value={formatMoney(record.total_cost_usd)}
                    />
                    {record.billing_mode === "non_tokens" ? (
                      <DetailRow
                        label={titleForLocale(locale, "图片数", "Images")}
                        value={formatCount(record.billing_units)}
                      />
                    ) : (
                      <>
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "总 Token",
                            "Total tokens",
                          )}
                          value={formatCount(record.total_tokens)}
                        />
                        <DetailRow
                          label={titleForLocale(locale, "输入", "Input")}
                          value={formatCount(record.input_tokens)}
                        />
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "图片输入",
                            "Image input",
                          )}
                          value={formatCount(record.image_input_tokens)}
                        />
                        <DetailRow
                          label={titleForLocale(locale, "输出", "Output")}
                          value={formatCount(record.output_tokens)}
                        />
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "缓存读取",
                            "Cache read",
                          )}
                          value={formatCount(record.cache_read_input_tokens)}
                        />
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "缓存写入",
                            "Cache write",
                          )}
                          value={formatCount(record.cache_write_input_tokens)}
                        />
                        <DetailRow
                          label={titleForLocale(
                            locale,
                            "缓存命中率",
                            "Cache hit rate",
                          )}
                          value={formatCacheHitRate(record)}
                        />
                        <DetailRow
                          label={titleForLocale(locale, "首字", "First token")}
                          value={formatMs(record.first_token_latency_ms)}
                        />
                      </>
                    )}
                  </DetailBlock>
                </TabsContent>

                {relayLogBodyEnabled && (detail || (loading && !error)) ? (
                  <TabsContent
                    value="payloads"
                    className="mt-0 space-y-section"
                  >
                    {record ? (
                      <div className="flex justify-end">
                        <Button
                          type="button"
                          variant="outline"
                          size="xs"
                          className="h-7 gap-relationship px-control text-xs"
                          onClick={() => {
                            const curl = generateCurl(
                              record,
                              detail?.request_content,
                            );
                            void copyText(curl, locale);
                          }}
                        >
                          <Terminal className="size-3.5 stroke-1" />
                          {titleForLocale(locale, "复制 cURL", "Copy cURL")}
                        </Button>
                      </div>
                    ) : null}
                    <JsonSection
                      title={titleForLocale(locale, "请求正文", "Request")}
                      value={detail?.request_content ?? ""}
                      locale={locale}
                      loading={loading && !detail}
                    />
                    <JsonSection
                      title={titleForLocale(locale, "响应正文", "Response")}
                      value={detail?.response_content ?? ""}
                      locale={locale}
                      loading={loading && !detail}
                    />
                  </TabsContent>
                ) : null}
              </Tabs>
            </>
          ) : null}
        </div>
        {record?.can_cancel ? (
          <SheetFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isCancelling}
              onClick={() => onCancel(record.id)}
            >
              {titleForLocale(locale, "取消请求", "Cancel request")}
            </Button>
          </SheetFooter>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
