import { CornerDownRight, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/Table";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/Tooltip";
import type { RequestLogItem } from "@/lib/api/requests";
import { cn } from "@/lib/classNames";
import { formatLogDateTime } from "@/lib/datetime";
import type { Locale } from "@/lib/I18nContext";
import { titleForLocale } from "@/lib/I18nContext";
import { protocolLabel } from "@/lib/protocols";
import { RequestOutcomeBadge } from "./RequestSummaryFields";
import { formatUserAgentDisplay } from "./requestUserAgent";
import {
  formatCacheHitRate,
  formatChannelCredentialLabel,
  formatGatewayKeyLabel,
  formatMaybeCount,
  formatMaybeMoney,
  formatMs,
  formatOutputTps,
  getDistinctUpstreamModelName,
  getRequestModelDisplayName,
  privacyActionLabel,
  privacyOutcomeLabel,
} from "./requestView";

type Props = {
  locale: Locale;
  items: RequestLogItem[];
  loading: boolean;
  emptyLabel: string;
  timeZone: string;
  onOpenDetail: (id: number, trigger: HTMLButtonElement | null) => void;
  onCancel: (id: number) => void;
  cancellingId?: number;
};

function isRunning(item: RequestLogItem) {
  return (
    item.lifecycle_status === "connecting" ||
    item.lifecycle_status === "streaming"
  );
}

function ModelCell({ item, locale }: { item: RequestLogItem; locale: Locale }) {
  const name = item.requested_group_name || getRequestModelDisplayName(item);
  const resolved = item.resolved_group_name?.trim();
  const upstream = getDistinctUpstreamModelName(item);
  const channel = formatChannelCredentialLabel(item, locale);
  const display = item.reasoning_effort
    ? `${name} ${item.reasoning_effort}`
    : name;
  const lines = [
    {
      label: titleForLocale(locale, "请求模型", "Requested model"),
      value: display,
    },
    resolved && resolved !== name
      ? {
          label: titleForLocale(locale, "执行模型组", "Resolved group"),
          value: resolved,
        }
      : null,
    upstream
      ? {
          label: titleForLocale(locale, "上游模型", "Upstream"),
          value: upstream,
        }
      : null,
    {
      label: titleForLocale(locale, "渠道", "Channel"),
      value: channel,
    },
    item.gateway_key_id
      ? {
          label: titleForLocale(locale, "网关密钥", "Gateway key"),
          value: formatGatewayKeyLabel(item, locale),
        }
      : null,
    item.rate_multiplier === null
      ? null
      : {
          label: titleForLocale(locale, "倍率", "Rate"),
          value: `${item.rate_multiplier}x`,
        },
    {
      label: titleForLocale(locale, "协议", "Protocol"),
      value: protocolLabel(item.protocol, locale),
    },
    {
      label: titleForLocale(locale, "模式", "Mode"),
      value: item.is_stream
        ? titleForLocale(locale, "流式", "Stream")
        : titleForLocale(locale, "非流式", "Non-stream"),
    },
  ].filter((line): line is { label: string; value: string } => line !== null);
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div className="grid w-fit max-w-[260px] min-w-0 gap-px">
          <div className="truncate font-medium leading-4">{display}</div>
          <div className="truncate text-xs leading-4 text-muted-foreground">
            {channel}
          </div>
          {resolved && resolved !== name ? (
            <div className="flex min-w-0 items-center gap-1 font-mono text-xs leading-4 text-muted-foreground">
              <CornerDownRight className="size-3.5 shrink-0 stroke-1" />
              <span className="min-w-0 truncate">{resolved}</span>
            </div>
          ) : null}
          {upstream ? (
            <div className="truncate font-mono text-xs leading-4 text-muted-foreground">
              {upstream}
            </div>
          ) : null}
        </div>
      </TooltipTrigger>
      <TooltipContent side="top" className="max-w-sm">
        <div className="min-w-52 space-y-1 text-xs">
          {lines.map((line) => (
            <div
              key={line.label}
              className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-6"
            >
              <span className="whitespace-nowrap text-left">{line.label}</span>
              <span className="min-w-0 break-words text-right [overflow-wrap:anywhere]">
                {line.value}
              </span>
            </div>
          ))}
        </div>
      </TooltipContent>
    </Tooltip>
  );
}

function UsageAndCostCell({
  item,
  locale,
  pending,
}: {
  item: RequestLogItem;
  locale: Locale;
  pending: boolean;
}) {
  const totalCost = formatMaybeMoney(item.total_cost_usd, pending);
  const cacheHitRate =
    pending && !item.input_tokens ? "-" : formatCacheHitRate(item);
  const hasCacheHit = item.input_tokens > 0 && item.cache_read_input_tokens > 0;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <dl className="grid w-max cursor-default grid-cols-[auto_auto] gap-x-3 gap-y-0.5 whitespace-nowrap text-xs leading-4">
          {item.billing_mode === "non_tokens" ? (
            <>
              <dt className="text-muted-foreground">
                {titleForLocale(locale, "图片", "Images")}
              </dt>
              <dd className="text-right tabular-nums">
                {formatMaybeCount(item.billing_units, pending)}
              </dd>
            </>
          ) : (
            <>
              <dt className="text-muted-foreground">
                {titleForLocale(locale, "输入 / 输出", "In / Out")}
              </dt>
              <dd className="text-right tabular-nums">
                {formatMaybeCount(item.input_tokens, pending)}
                <span className="px-1 text-muted-foreground">/</span>
                {formatMaybeCount(item.output_tokens, pending)}
              </dd>
              <dt className="text-muted-foreground">
                {titleForLocale(locale, "缓存率", "Cache rate")}
              </dt>
              <dd
                className={cn(
                  "text-right tabular-nums",
                  hasCacheHit ? "text-foreground" : "text-muted-foreground",
                )}
              >
                {cacheHitRate}
              </dd>
            </>
          )}
          <dt className="text-muted-foreground">
            {titleForLocale(locale, "费用", "Cost")}
          </dt>
          <dd className="text-right font-medium tabular-nums">{totalCost}</dd>
        </dl>
      </TooltipTrigger>
      <TooltipContent side="top" className="min-w-40">
        <div className="grid gap-1.5 text-xs">
          {item.billing_mode === "non_tokens" ? (
            <div className="flex justify-between gap-5">
              <span>{titleForLocale(locale, "图片数", "Images")}</span>
              <span className="tabular-nums">{item.billing_units}</span>
            </div>
          ) : (
            <>
              <div className="flex justify-between gap-5">
                <span>
                  {titleForLocale(locale, "输入 Token", "Input tokens")}
                </span>
                <span className="tabular-nums">{item.input_tokens}</span>
              </div>
              <div className="flex justify-between gap-5">
                <span>
                  {titleForLocale(locale, "输出 Token", "Output tokens")}
                </span>
                <span className="tabular-nums">{item.output_tokens}</span>
              </div>
              <div className="flex justify-between gap-5">
                <span>{titleForLocale(locale, "缓存读", "Cache read")}</span>
                <span className="tabular-nums">
                  {item.cache_read_input_tokens}
                </span>
              </div>
              <div className="flex justify-between gap-5">
                <span>{titleForLocale(locale, "缓存写", "Cache write")}</span>
                <span className="tabular-nums">
                  {item.cache_write_input_tokens}
                </span>
              </div>
              <div className="flex justify-between gap-5">
                <span>
                  {titleForLocale(locale, "缓存命中率", "Cache hit rate")}
                </span>
                <span className="tabular-nums">{formatCacheHitRate(item)}</span>
              </div>
            </>
          )}
          <div className="flex items-center justify-between gap-5">
            <span>{titleForLocale(locale, "输入费用", "Input cost")}</span>
            <span className="tabular-nums">
              {formatMaybeMoney(item.input_cost_usd, pending)}
            </span>
          </div>
          <div className="flex items-center justify-between gap-5">
            <span>{titleForLocale(locale, "输出费用", "Output cost")}</span>
            <span className="tabular-nums">
              {formatMaybeMoney(item.output_cost_usd, pending)}
            </span>
          </div>
          <div className="flex items-center justify-between gap-5 font-medium">
            <span>{titleForLocale(locale, "合计", "Total")}</span>
            <span className="tabular-nums">{totalCost}</span>
          </div>
        </div>
      </TooltipContent>
    </Tooltip>
  );
}

function LatencyCell({
  item,
  locale,
  elapsedMs,
}: {
  item: RequestLogItem;
  locale: Locale;
  elapsedMs: number;
}) {
  // shortcut: 总耗时含重试等待，精确测速时需单独记录生成耗时。
  return (
    <dl className="grid w-max grid-cols-[auto_auto] gap-x-3 gap-y-0.5 whitespace-nowrap text-xs leading-4">
      <dt className="text-muted-foreground">
        {titleForLocale(locale, "首字", "First token")}
      </dt>
      <dd className="text-right tabular-nums">
        {item.billing_mode !== "non_tokens" && item.first_token_latency_ms > 0
          ? formatMs(item.first_token_latency_ms)
          : "-"}
      </dd>
      <dt className="text-muted-foreground">
        {titleForLocale(locale, "总耗时", "Total")}
      </dt>
      <dd className="text-right tabular-nums">{formatMs(elapsedMs)}</dd>
      <dt className="text-muted-foreground">
        {titleForLocale(locale, "输出 TPS", "Output TPS")}
      </dt>
      <dd className="text-right tabular-nums">
        {formatOutputTps(item, elapsedMs)}
      </dd>
    </dl>
  );
}

function CancelPillButton({
  locale,
  disabled,
  onClick,
}: {
  locale: Locale;
  disabled: boolean;
  onClick: (event: React.MouseEvent<HTMLButtonElement>) => void;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="xs"
          disabled={disabled}
          aria-label={titleForLocale(locale, "取消请求", "Cancel request")}
          onClick={onClick}
          className="h-5 gap-1 rounded-full px-2 font-normal text-muted-foreground shadow-none hover:border-destructive/35 hover:bg-destructive/10 hover:text-destructive"
        >
          <X className="size-3! stroke-[1.75]" />
          <span>
            {disabled
              ? titleForLocale(locale, "取消中", "Cancelling")
              : titleForLocale(locale, "取消", "Cancel")}
          </span>
        </Button>
      </TooltipTrigger>
      <TooltipContent side="top">
        {titleForLocale(locale, "取消请求", "Cancel request")}
      </TooltipContent>
    </Tooltip>
  );
}

function ResultCell({
  item,
  locale,
  onCancel,
  cancellingId,
}: {
  item: RequestLogItem;
  locale: Locale;
  onCancel?: (id: number) => void;
  cancellingId?: number;
}) {
  return (
    <div className="grid w-max max-w-full gap-1">
      <div className="flex flex-wrap items-center gap-1.5">
        <RequestOutcomeBadge
          status={item.lifecycle_status}
          statusCode={item.status_code}
          locale={locale}
          errorMessage={item.error_message}
          privacyStatus={item.privacy_status}
        />
        {item.can_cancel && onCancel ? (
          <CancelPillButton
            locale={locale}
            disabled={cancellingId === item.id}
            onClick={(event) => {
              event.stopPropagation();
              onCancel(item.id);
            }}
          />
        ) : null}
        {item.attempt_count > 1 ? (
          <span className="text-xs tabular-nums text-muted-foreground">
            {titleForLocale(
              locale,
              `${item.attempt_count} 次尝试`,
              `${item.attempt_count} attempts`,
            )}
          </span>
        ) : null}
      </div>
      {item.privacy_count > 0 ? (
        <span className="text-xs text-muted-foreground">
          {privacyActionLabel(item.privacy_action, locale)} ·{" "}
          {item.privacy_count} {titleForLocale(locale, "项", "items")}
        </span>
      ) : null}
      {item.privacy_status &&
      ["detection_error", "history_error", "restoration_error"].includes(
        item.privacy_status,
      ) ? (
        <span className="text-xs text-destructive">
          {privacyOutcomeLabel(item, locale)}
        </span>
      ) : null}
    </div>
  );
}

export function RequestsTable({
  locale,
  items,
  loading,
  emptyLabel,
  timeZone,
  onOpenDetail,
  onCancel,
  cancellingId,
}: Props) {
  const hasRunning = items.some(isRunning);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!hasRunning) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasRunning]);

  return (
    <>
      <div className="space-y-2 md:hidden">
        {loading && items.length === 0 ? (
          <p className="rounded-xl bg-muted/40 px-3 py-8 text-center text-sm text-muted-foreground">
            {titleForLocale(locale, "加载中...", "Loading...")}
          </p>
        ) : null}
        {!loading && items.length === 0 ? (
          <p className="rounded-xl bg-muted/40 px-3 py-8 text-center text-sm text-muted-foreground">
            {emptyLabel}
          </p>
        ) : null}
        {items.map((item) => {
          const running = isRunning(item);
          const elapsedMs = running
            ? Math.max(
                now - new Date(item.created_at).getTime(),
                item.latency_ms,
                0,
              )
            : item.latency_ms;
          return (
            <article
              key={item.id}
              className="rounded-xl border border-border/70 bg-card px-3 py-2.5"
            >
              <button
                type="button"
                className="grid w-full gap-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-haspopup="dialog"
                aria-label={titleForLocale(
                  locale,
                  `查看请求日志 ${item.id}`,
                  `View request log ${item.id}`,
                )}
                onClick={(event) => onOpenDetail(item.id, event.currentTarget)}
              >
                <div className="flex min-w-0 items-start justify-between gap-3">
                  <ModelCell item={item} locale={locale} />
                  <span className="shrink-0 font-mono text-xs text-muted-foreground">
                    #{item.id}
                  </span>
                </div>
                <div className="flex flex-wrap items-end justify-between gap-3">
                  <ResultCell item={item} locale={locale} />
                  <LatencyCell
                    item={item}
                    locale={locale}
                    elapsedMs={elapsedMs}
                  />
                </div>
                <div className="flex flex-wrap items-end justify-between gap-3 text-xs text-muted-foreground">
                  <span>
                    {formatLogDateTime(item.created_at, locale, timeZone)}
                  </span>
                  <UsageAndCostCell
                    item={item}
                    locale={locale}
                    pending={running}
                  />
                </div>
              </button>
              {item.can_cancel ? (
                <div className="mt-2 flex justify-end border-t border-border/50 pt-2">
                  <CancelPillButton
                    locale={locale}
                    disabled={cancellingId === item.id}
                    onClick={() => onCancel(item.id)}
                  />
                </div>
              ) : null}
            </article>
          );
        })}
      </div>

      <div className="hidden md:block">
        <Table className="min-w-[840px]">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-[136px] min-w-[136px]">
                {titleForLocale(locale, "请求", "Request")}
              </TableHead>
              <TableHead className="w-[24%] min-w-[200px]">
                {titleForLocale(locale, "模型与渠道", "Model & channel")}
              </TableHead>
              <TableHead className="w-[22%] min-w-[164px]">
                {titleForLocale(locale, "结果", "Result")}
              </TableHead>
              <TableHead className="w-[18%] min-w-[128px]">
                {titleForLocale(locale, "耗时", "Latency")}
              </TableHead>
              <TableHead className="w-[22%] min-w-[176px]">
                {titleForLocale(locale, "用量与费用", "Usage & cost")}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading && items.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={5}
                  className="h-32 text-center text-muted-foreground"
                >
                  {titleForLocale(locale, "加载中...", "Loading...")}
                </TableCell>
              </TableRow>
            ) : null}
            {!loading && items.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={5}
                  className="h-32 text-center text-muted-foreground"
                >
                  {emptyLabel}
                </TableCell>
              </TableRow>
            ) : null}
            {items.map((item) => {
              const running = isRunning(item);
              const elapsedMs = running
                ? Math.max(
                    now - new Date(item.created_at).getTime(),
                    item.latency_ms,
                    0,
                  )
                : item.latency_ms;
              return (
                <TableRow
                  key={item.id}
                  className="cursor-pointer"
                  onClick={(event) =>
                    onOpenDetail(
                      item.id,
                      event.currentTarget.querySelector<HTMLButtonElement>(
                        "[data-request-detail]",
                      ),
                    )
                  }
                >
                  <TableCell className="py-1.5">
                    <div className="grid gap-0.5">
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        data-request-detail
                        className="-mx-1.5 w-fit font-mono font-normal text-foreground"
                        aria-haspopup="dialog"
                        aria-label={titleForLocale(
                          locale,
                          `查看请求日志 ${item.id}`,
                          `View request log ${item.id}`,
                        )}
                        onClick={(event) => {
                          event.stopPropagation();
                          onOpenDetail(item.id, event.currentTarget);
                        }}
                      >
                        #{item.id}
                      </Button>
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <span className="cursor-default whitespace-nowrap text-xs text-muted-foreground">
                            {formatLogDateTime(
                              item.created_at,
                              locale,
                              timeZone,
                            )}
                          </span>
                        </TooltipTrigger>
                        <TooltipContent side="top" className="max-w-sm">
                          {item.user_agent
                            ? formatUserAgentDisplay(
                                item.user_agent,
                                locale,
                                item.agent,
                              )
                            : titleForLocale(
                                locale,
                                "未知客户端",
                                "Unknown client",
                              )}
                        </TooltipContent>
                      </Tooltip>
                    </div>
                  </TableCell>
                  <TableCell>
                    <ModelCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <ResultCell
                      item={item}
                      locale={locale}
                      onCancel={onCancel}
                      cancellingId={cancellingId}
                    />
                  </TableCell>
                  <TableCell>
                    <LatencyCell
                      item={item}
                      locale={locale}
                      elapsedMs={elapsedMs}
                    />
                  </TableCell>
                  <TableCell>
                    <UsageAndCostCell
                      item={item}
                      locale={locale}
                      pending={running}
                    />
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </>
  );
}
