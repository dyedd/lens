import { Terminal } from "lucide-react";
import type { ReactNode } from "react";
import { toast } from "sonner";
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
  formatGatewayKeyLabel,
  formatInternalCredentialLabel,
  formatMoney,
  formatMs,
  formatOutputTps,
  getDistinctUpstreamModelName,
  getRequestModelDisplayName,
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
    <div className="grid grid-cols-[112px_minmax(0,1fr)] gap-3 border-b border-border/50 py-2.5 last:border-b-0">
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
  title: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-1.5">
      <h4 className="text-xs font-medium text-muted-foreground">{title}</h4>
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
          value={attempt.error_message.trim()}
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
    <section className="space-y-2">
      <div className="flex items-center justify-between gap-3 px-1">
        <h4 className="text-xs font-medium text-foreground/88">{title}</h4>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs shadow-none"
          disabled={loading || empty}
          onClick={() => void copyText(formatted, locale)}
        >
          JSON
        </Button>
      </div>
      {loading ? (
        <p className="rounded-md bg-muted/35 px-3 py-6 text-center text-xs leading-5 text-muted-foreground">
          {titleForLocale(locale, "正在加载...", "Loading...")}
        </p>
      ) : empty ? (
        <p className="rounded-md bg-muted/35 px-3 py-2 text-xs leading-5 text-muted-foreground">
          {titleForLocale(locale, "无内容", "No content")}
        </p>
      ) : (
        <pre className="max-h-[320px] overflow-auto rounded-md bg-muted/35 p-3 text-xs leading-5 text-foreground/86">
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
  const modelName = record ? getRequestModelDisplayName(record) : "";
  const upstream = record ? getDistinctUpstreamModelName(record) : null;
  const time = record
    ? formatLogDateTime(record.created_at, locale, timeZone)
    : "";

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

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {error ? (
            <p className="text-xs text-muted-foreground">
              {error instanceof Error
                ? error.message
                : titleForLocale(
                    locale,
                    "无法读取日志详情",
                    "Unable to read log detail",
                  )}
            </p>
          ) : null}
          {!record && loading ? (
            <p className="text-xs text-muted-foreground">
              {titleForLocale(locale, "正在加载详情...", "Loading detail...")}
            </p>
          ) : null}
          {record ? (
            <>
              <div className="grid grid-cols-2 gap-3 pb-1 sm:grid-cols-4">
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "状态", "Status")}
                  </div>
                  <div className="mt-1 truncate text-[13px] font-semibold text-card-foreground">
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
                    {titleForLocale(locale, "协议", "Protocol")}
                  </div>
                  <div className="mt-1 truncate text-[13px] font-semibold text-card-foreground">
                    {protocolLabel(record.protocol, locale)}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "请求模型", "Request model")}
                  </div>
                  <div className="mt-1 truncate text-[13px] font-semibold text-card-foreground">
                    {record.requested_group_name || modelName}
                  </div>
                </div>
                <div className="min-w-0">
                  <div className="text-xs text-muted-foreground">
                    {titleForLocale(locale, "隐私处理", "Privacy")}
                  </div>
                  <div className="mt-1 truncate text-[13px] font-semibold text-card-foreground">
                    {privacyOutcomeLabel(record, locale)}
                  </div>
                </div>
              </div>
              <Tabs defaultValue="request" className="space-y-4">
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

                <TabsContent value="request" className="mt-0 space-y-4">
                  {detail ? (
                    <DetailBlock
                      title={titleForLocale(locale, "隐私处理", "Privacy")}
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
                                    <div className="mt-1.5 max-h-56 space-y-1 overflow-y-auto">
                                      {entries.map((entry) => {
                                        const kindLabel =
                                          privacyPlaceholderKindLabel(
                                            entry.placeholder,
                                            locale,
                                          );
                                        return (
                                          <div
                                            key={entry.placeholder}
                                            className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 rounded-md bg-muted/40 px-2 py-1 text-[11px] leading-4"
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
                          label={titleForLocale(locale, "状态", "Status")}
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
                  <DetailBlock
                    title={titleForLocale(locale, "请求", "Request")}
                  >
                    <DetailRow label="ID" value={record.id} mono />
                    <DetailRow
                      label={titleForLocale(locale, "客户端", "Client")}
                      value={
                        record.user_agent
                          ? formatUserAgentDisplay(record.user_agent, locale)
                          : "-"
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
                    {record.error_message?.trim() ? (
                      <DetailRow
                        label={titleForLocale(locale, "错误", "Error")}
                        value={record.error_message.trim()}
                      />
                    ) : null}
                  </DetailBlock>
                </TabsContent>

                <TabsContent value="routing" className="mt-0 space-y-4">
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
                      label={titleForLocale(locale, "协议", "Protocol")}
                      value={protocolLabel(record.protocol, locale)}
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
                          key={`${attempt.channel_id}-${index}`}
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

                <TabsContent value="usage" className="mt-0 space-y-4">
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
                  <TabsContent value="payloads" className="mt-0 space-y-4">
                    {record ? (
                      <div className="flex justify-end">
                        <Button
                          type="button"
                          variant="outline"
                          size="xs"
                          className="h-7 gap-1 px-2 text-xs"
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
