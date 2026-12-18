import {
  CheckCircle2,
  CircleAlert,
  CircleDot,
  LoaderCircle,
  ShieldCheck,
  X,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { SelectionActionBar } from "@/components/ui/SelectionActionBar";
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
  onCancelSelected: (ids: number[]) => void;
};

function isRunning(item: RequestLogItem) {
  return (
    item.lifecycle_status === "connecting" ||
    item.lifecycle_status === "streaming"
  );
}

function RequestMarker({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  const statusIcon =
    item.lifecycle_status === "succeeded" ? (
      <CheckCircle2 className="size-3.5 text-foreground/70" />
    ) : item.lifecycle_status === "failed" ? (
      <CircleAlert className="size-3.5 text-destructive" />
    ) : item.lifecycle_status === "cancelled" ? (
      <XCircle className="size-3.5 text-muted-foreground" />
    ) : item.lifecycle_status === "streaming" ? (
      <LoaderCircle className="size-3.5 animate-spin text-muted-foreground" />
    ) : (
      <CircleDot className="size-3.5 text-muted-foreground" />
    );
  const statusText = {
    connecting: titleForLocale(locale, "连接中", "Connecting"),
    streaming: titleForLocale(locale, "响应中", "Streaming"),
    succeeded: titleForLocale(locale, "成功", "Success"),
    failed: titleForLocale(locale, "失败", "Failed"),
    cancelled: titleForLocale(locale, "已取消", "Cancelled"),
  }[item.lifecycle_status];
  const details = [
    statusText,
    item.status_code == null ? null : String(item.status_code),
    item.lifecycle_status === "succeeded"
      ? item.is_stream
        ? titleForLocale(locale, "流式", "Streaming")
        : titleForLocale(locale, "非流式", "Non-streaming")
      : null,
    item.privacy_count > 0
      ? titleForLocale(locale, "已脱敏", "Redacted")
      : null,
  ].filter(Boolean);
  return (
    <div className="flex items-center gap-relationship">
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            className="inline-flex size-5 items-center justify-center rounded-full bg-muted/55"
            aria-label={details.join(" · ")}
          >
            {statusIcon}
          </span>
        </TooltipTrigger>
        <TooltipContent side="top">{details.join(" · ")}</TooltipContent>
      </Tooltip>
      {item.lifecycle_status === "succeeded" && item.is_stream ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="inline-flex size-5 items-center justify-center rounded-full bg-muted/55">
              <span className="text-[10px] font-medium text-muted-foreground">
                S
              </span>
            </span>
          </TooltipTrigger>
          <TooltipContent side="top">
            {titleForLocale(locale, "流式", "Streaming")}
          </TooltipContent>
        </Tooltip>
      ) : null}
      {item.privacy_count > 0 ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="inline-flex size-5 items-center justify-center rounded-full bg-muted/55">
              <ShieldCheck className="size-3.5 text-muted-foreground" />
            </span>
          </TooltipTrigger>
          <TooltipContent side="top">
            {titleForLocale(locale, "已脱敏", "Redacted")}
          </TooltipContent>
        </Tooltip>
      ) : null}
    </div>
  );
}

function ModelCell({ item }: { item: RequestLogItem }) {
  const name = item.requested_group_name || getRequestModelDisplayName(item);
  const resolved = item.resolved_group_name?.trim();
  const upstream = getDistinctUpstreamModelName(item);
  const display = item.reasoning_effort
    ? `${name} ${item.reasoning_effort}`
    : name;
  return (
    <div className="grid min-w-0 gap-relationship">
      <div className="truncate text-[13px] font-medium leading-4">
        {display}
      </div>
      {resolved && resolved !== name ? (
        <div className="truncate text-xs leading-4 text-muted-foreground">
          {resolved}
        </div>
      ) : null}
      {upstream ? (
        <div className="truncate font-mono text-xs leading-4 text-muted-foreground">
          {upstream}
        </div>
      ) : null}
    </div>
  );
}

function ChannelKeyCell({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  return (
    <div className="grid min-w-0 gap-relationship">
      <div className="truncate text-[13px] leading-4">
        {formatChannelCredentialLabel(item, locale)}
      </div>
      <div className="truncate text-xs leading-4 text-muted-foreground">
        {formatGatewayKeyLabel(item, locale)}
      </div>
    </div>
  );
}

function ClientProtocolCell({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  return (
    <div className="grid min-w-0">
      <span className="truncate text-[13px] leading-4">
        {protocolLabel(item.protocol, locale)}
      </span>
    </div>
  );
}

function ChannelProtocolCell({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  const protocol = item.upstream_protocol;
  return (
    <div className="grid min-w-0 gap-relationship">
      <span className="truncate text-[13px] leading-4">
        {protocol
          ? protocolLabel(protocol, locale)
          : titleForLocale(locale, "未记录", "Not recorded")}
      </span>
    </div>
  );
}

function UserAgentCell({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  const { client, platform } = item.user_agent
    ? formatUserAgentDisplay(item.user_agent, locale)
    : {
        client: titleForLocale(locale, "未知", "Unknown"),
        platform: null,
      };
  return (
    <div className="grid min-w-0 gap-relationship">
      <span className="max-w-40 truncate text-[13px] leading-4">{client}</span>
      {platform ? (
        <span className="text-xs leading-4 text-muted-foreground">
          {platform}
        </span>
      ) : null}
    </div>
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
        <dl className="grid w-max cursor-default grid-cols-[auto_auto] gap-x-field gap-y-relationship whitespace-nowrap text-xs leading-4">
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
                <span className="px-relationship text-muted-foreground">/</span>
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
        <div className="grid gap-control text-xs">
          {item.billing_mode === "non_tokens" ? (
            <div className="flex justify-between gap-panel">
              <span>{titleForLocale(locale, "图片数", "Images")}</span>
              <span className="tabular-nums">{item.billing_units}</span>
            </div>
          ) : (
            <>
              <div className="flex justify-between gap-panel">
                <span>
                  {titleForLocale(locale, "输入 Token", "Input tokens")}
                </span>
                <span className="tabular-nums">{item.input_tokens}</span>
              </div>
              <div className="flex justify-between gap-panel">
                <span>
                  {titleForLocale(locale, "输出 Token", "Output tokens")}
                </span>
                <span className="tabular-nums">{item.output_tokens}</span>
              </div>
              <div className="flex justify-between gap-panel">
                <span>{titleForLocale(locale, "缓存读", "Cache read")}</span>
                <span className="tabular-nums">
                  {item.cache_read_input_tokens}
                </span>
              </div>
              <div className="flex justify-between gap-panel">
                <span>{titleForLocale(locale, "缓存写", "Cache write")}</span>
                <span className="tabular-nums">
                  {item.cache_write_input_tokens}
                </span>
              </div>
              <div className="flex justify-between gap-panel">
                <span>
                  {titleForLocale(locale, "缓存命中率", "Cache hit rate")}
                </span>
                <span className="tabular-nums">{formatCacheHitRate(item)}</span>
              </div>
            </>
          )}
          <div className="flex items-center justify-between gap-panel">
            <span>{titleForLocale(locale, "输入费用", "Input cost")}</span>
            <span className="tabular-nums">
              {formatMaybeMoney(item.input_cost_usd, pending)}
            </span>
          </div>
          <div className="flex items-center justify-between gap-panel">
            <span>{titleForLocale(locale, "输出费用", "Output cost")}</span>
            <span className="tabular-nums">
              {formatMaybeMoney(item.output_cost_usd, pending)}
            </span>
          </div>
          <div className="flex items-center justify-between gap-panel font-medium">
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
    <dl className="grid w-max grid-cols-[auto_auto] gap-x-field gap-y-relationship whitespace-nowrap text-xs leading-4">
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
          className="h-5 gap-relationship rounded-full px-control font-normal text-muted-foreground shadow-none hover:border-destructive/35 hover:bg-destructive/10 hover:text-destructive"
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

export function RequestsTable({
  locale,
  items,
  loading,
  emptyLabel,
  timeZone,
  onOpenDetail,
  onCancel,
  cancellingId,
  onCancelSelected,
}: Props) {
  const hasRunning = items.some(isRunning);
  const [now, setNow] = useState(() => Date.now());
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const cancellableItems = useMemo(
    () => items.filter((item) => item.can_cancel),
    [items],
  );
  const selectedCancellableIds = selectedIds.filter((id) =>
    cancellableItems.some((item) => item.id === id),
  );
  const allSelected =
    cancellableItems.length > 0 &&
    selectedCancellableIds.length === cancellableItems.length;
  useEffect(() => {
    if (!hasRunning) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasRunning]);

  return (
    <>
      <SelectionActionBar
        locale={locale}
        count={selectedCancellableIds.length}
        onClear={() => setSelectedIds([])}
      >
        <Button
          type="button"
          size="xs"
          variant="outline"
          onClick={() => {
            onCancelSelected(selectedCancellableIds);
            setSelectedIds([]);
          }}
        >
          {titleForLocale(locale, "取消选中", "Cancel selected")}
        </Button>
      </SelectionActionBar>
      <div className="space-y-control md:hidden">
        {loading && items.length === 0 ? (
          <p className="rounded-xl bg-muted/40 px-field py-page text-center text-sm text-muted-foreground">
            {titleForLocale(locale, "加载中...", "Loading...")}
          </p>
        ) : null}
        {!loading && items.length === 0 ? (
          <p className="rounded-xl bg-muted/40 px-field py-page text-center text-sm text-muted-foreground">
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
              className="relative rounded-xl border border-border/70 bg-card p-field"
            >
              {item.can_cancel ? (
                <Checkbox
                  checked={selectedCancellableIds.includes(item.id)}
                  onCheckedChange={(checked) =>
                    setSelectedIds((ids) =>
                      checked
                        ? [...new Set([...ids, item.id])]
                        : ids.filter((id) => id !== item.id),
                    )
                  }
                  aria-label={titleForLocale(
                    locale,
                    `选择请求 ${item.id}`,
                    `Select request ${item.id}`,
                  )}
                  className="absolute left-field top-field"
                />
              ) : null}
              <button
                type="button"
                className={cn(
                  "grid w-full gap-control text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  item.can_cancel && "pl-region",
                )}
                aria-haspopup="dialog"
                aria-label={titleForLocale(
                  locale,
                  `查看请求日志 ${item.id}`,
                  `View request log ${item.id}`,
                )}
                onClick={(event) => onOpenDetail(item.id, event.currentTarget)}
              >
                <div className="flex min-w-0 items-start justify-between gap-field">
                  <ModelCell item={item} />
                  <RequestMarker item={item} locale={locale} />
                </div>
                <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-control text-[11px] text-muted-foreground">
                  <span className="whitespace-nowrap font-mono tabular-nums">
                    #{item.id}
                  </span>
                  <span className="whitespace-nowrap text-right tabular-nums">
                    {formatLogDateTime(item.created_at, locale, timeZone)}
                  </span>
                </div>
                <div className="grid min-w-0 grid-cols-2 gap-x-field gap-y-control text-left [&>*]:min-w-0">
                  <div className="grid gap-relationship">
                    <span className="text-[11px] leading-3 text-muted-foreground">
                      {titleForLocale(locale, "渠道", "Channel")}
                    </span>
                    <ChannelKeyCell item={item} locale={locale} />
                  </div>
                  <div className="grid gap-relationship">
                    <span className="text-[11px] leading-3 text-muted-foreground">
                      {titleForLocale(locale, "用户代理", "User-Agent")}
                    </span>
                    <UserAgentCell item={item} locale={locale} />
                  </div>
                  <div className="grid gap-relationship">
                    <span className="text-[11px] leading-3 text-muted-foreground">
                      {titleForLocale(locale, "客户端协议", "Client protocol")}
                    </span>
                    <ClientProtocolCell item={item} locale={locale} />
                  </div>
                  <div className="grid gap-relationship">
                    <span className="text-[11px] leading-3 text-muted-foreground">
                      {titleForLocale(locale, "渠道协议", "Channel protocol")}
                    </span>
                    <ChannelProtocolCell item={item} locale={locale} />
                  </div>
                </div>
                <div className="grid grid-cols-2 items-start gap-field border-t border-border/50 pt-control">
                  <LatencyCell
                    item={item}
                    locale={locale}
                    elapsedMs={elapsedMs}
                  />
                  <UsageAndCostCell
                    item={item}
                    locale={locale}
                    pending={running}
                  />
                </div>
              </button>
              {item.can_cancel ? (
                <div className="mt-control flex justify-end border-t border-border/50 pt-control">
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
        <Table className="min-w-[1420px]">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-10 min-w-10 px-control">
                <Checkbox
                  checked={allSelected}
                  onCheckedChange={(checked) =>
                    setSelectedIds(
                      checked ? cancellableItems.map((item) => item.id) : [],
                    )
                  }
                  aria-label={titleForLocale(
                    locale,
                    "选择可取消请求",
                    "Select cancellable requests",
                  )}
                />
              </TableHead>
              <TableHead className="w-[200px] min-w-[200px]">
                {titleForLocale(locale, "请求", "Request")}
              </TableHead>
              <TableHead className="min-w-[170px]">
                {titleForLocale(locale, "模型", "Model")}
              </TableHead>
              <TableHead className="min-w-[150px]">
                {titleForLocale(locale, "渠道与密钥", "Channel & key")}
              </TableHead>
              <TableHead className="min-w-[170px]">
                {titleForLocale(locale, "用户代理", "User-Agent")}
              </TableHead>
              <TableHead className="min-w-[150px]">
                {titleForLocale(locale, "客户端协议", "Client protocol")}
              </TableHead>
              <TableHead className="min-w-[170px]">
                {titleForLocale(locale, "渠道协议", "Channel protocol")}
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
                  colSpan={8}
                  className="h-32 text-center text-muted-foreground"
                >
                  {titleForLocale(locale, "加载中...", "Loading...")}
                </TableCell>
              </TableRow>
            ) : null}
            {!loading && items.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={8}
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
                  <TableCell className="px-control py-control">
                    {item.can_cancel ? (
                      <Checkbox
                        checked={selectedCancellableIds.includes(item.id)}
                        onCheckedChange={(checked) =>
                          setSelectedIds((ids) =>
                            checked
                              ? [...new Set([...ids, item.id])]
                              : ids.filter((id) => id !== item.id),
                          )
                        }
                        onClick={(event) => event.stopPropagation()}
                        aria-label={titleForLocale(
                          locale,
                          `选择请求 ${item.id}`,
                          `Select request ${item.id}`,
                        )}
                      />
                    ) : null}
                  </TableCell>
                  <TableCell className="py-control">
                    <div className="grid min-w-0 gap-relationship">
                      <div className="flex min-w-0 items-center gap-control">
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          data-request-detail
                          className="-ml-control w-fit font-mono font-normal text-foreground"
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
                        <RequestMarker item={item} locale={locale} />
                      </div>
                      <div className="flex min-w-0 flex-wrap items-center gap-control text-[11px] text-muted-foreground">
                        <span className="whitespace-nowrap tabular-nums">
                          {formatLogDateTime(item.created_at, locale, timeZone)}
                        </span>
                      </div>
                    </div>
                  </TableCell>
                  <TableCell>
                    <ModelCell item={item} />
                  </TableCell>
                  <TableCell>
                    <ChannelKeyCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <UserAgentCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <ClientProtocolCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <ChannelProtocolCell item={item} locale={locale} />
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
