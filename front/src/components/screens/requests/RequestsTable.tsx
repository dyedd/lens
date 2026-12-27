import {
  Activity,
  ArrowRight,
  CheckCircle2,
  CircleAlert,
  CircleDot,
  LoaderCircle,
  ShieldCheck,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDeleteDialog } from "@/components/ui/ConfirmDeleteDialog";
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
  formatChannelLabel,
  formatGatewayKeyLabel,
  formatInternalCredentialLabel,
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
  onDeleteSelected: (ids: number[]) => void;
};

function isRunning(item: RequestLogItem) {
  return (
    item.lifecycle_status === "connecting" ||
    item.lifecycle_status === "streaming"
  );
}

function isCancellable(item: RequestLogItem) {
  return item.can_cancel && isRunning(item);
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
      <CheckCircle2 className="size-4 text-muted-foreground" />
    ) : item.lifecycle_status === "failed" ? (
      <CircleAlert className="size-4 text-destructive" />
    ) : item.lifecycle_status === "cancelled" ? (
      <XCircle className="size-4 text-muted-foreground" />
    ) : item.lifecycle_status === "streaming" ? (
      <LoaderCircle className="size-4 animate-spin text-muted-foreground" />
    ) : (
      <CircleDot className="size-4 text-muted-foreground" />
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
  ].filter(Boolean);
  return (
    <div className="flex shrink-0 items-center gap-control">
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            className="inline-flex size-5 items-center justify-center"
            role="img"
            aria-label={details.join(" · ")}
          >
            {statusIcon}
          </span>
        </TooltipTrigger>
        <TooltipContent side="top">{details.join(" · ")}</TooltipContent>
      </Tooltip>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            className="inline-flex size-5 items-center justify-center text-muted-foreground"
            role="img"
            aria-label={titleForLocale(
              locale,
              item.is_stream ? "流式" : "非流式",
              item.is_stream ? "Streaming" : "Non-streaming",
            )}
          >
            {item.is_stream ? (
              <Activity className="size-4" />
            ) : (
              <ArrowRight className="size-4" />
            )}
          </span>
        </TooltipTrigger>
        <TooltipContent side="top">
          {titleForLocale(
            locale,
            item.is_stream ? "流式" : "非流式",
            item.is_stream ? "Streaming" : "Non-streaming",
          )}
        </TooltipContent>
      </Tooltip>
      {item.privacy_count > 0 ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <span
              className="inline-flex size-5 items-center justify-center text-muted-foreground"
              role="img"
              aria-label={titleForLocale(locale, "已脱敏", "Redacted")}
            >
              <ShieldCheck className="size-4" />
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

function ModelCell({ item, locale }: { item: RequestLogItem; locale: Locale }) {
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
      <RequestMarker item={item} locale={locale} />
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

function RouteValue({
  value,
  className,
}: {
  value: string;
  className?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn("truncate", className)}>{value}</span>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs break-all">{value}</TooltipContent>
    </Tooltip>
  );
}

function ChannelKeyCell({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  const channel = formatChannelLabel(item, locale);
  const provider =
    item.upstream_provider || titleForLocale(locale, "未识别", "Unknown");
  const credential = formatInternalCredentialLabel(item, locale) || "—";
  const gateway = formatGatewayKeyLabel(item, locale);
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1.2fr)_minmax(8rem,1fr)] gap-x-field gap-y-relationship text-xs leading-4 md:leading-5 md:grid-cols-[minmax(0,1fr)_7rem]">
      <div className="grid min-w-0 gap-relationship">
        <RouteValue value={channel} className="text-[13px]" />
        <RouteValue
          value={provider}
          className="rounded-full bg-muted/60 px-control py-relationship text-muted-foreground md:w-fit md:max-w-full md:py-0"
        />
      </div>
      <div className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-control gap-y-relationship">
        <span className="text-muted-foreground">
          {titleForLocale(locale, "渠道", "Channel")}
        </span>
        <RouteValue value={credential} />
        <span className="text-muted-foreground">Lens</span>
        <RouteValue value={gateway} />
      </div>
    </div>
  );
}

function ChannelKeyHeading({ locale }: { locale: Locale }) {
  return (
    <div className="grid grid-cols-[minmax(0,1.2fr)_minmax(8rem,1fr)] gap-x-field md:grid-cols-[minmax(0,1fr)_7rem]">
      <span>
        {titleForLocale(locale, "渠道 / 实际服务", "Channel / Served by")}
      </span>
      <span>{titleForLocale(locale, "密钥", "Keys")}</span>
    </div>
  );
}

function ProtocolSummaryCell({
  item,
  locale,
}: {
  item: RequestLogItem;
  locale: Locale;
}) {
  const clientProtocol = protocolLabel(item.protocol, locale);
  const channelProtocol = item.upstream_protocol
    ? protocolLabel(item.upstream_protocol, locale)
    : null;
  const converted = channelProtocol && item.upstream_protocol !== item.protocol;
  return (
    <div className="grid min-w-0 md:grid-rows-[1.25rem_1.25rem] items-center gap-relationship text-[13px] leading-4 md:leading-5">
      <span className="md:truncate">{clientProtocol}</span>
      {converted ? (
        <span className="inline-flex min-w-0 max-w-full items-center gap-relationship min-h-5 justify-self-start rounded-full bg-muted/60 px-relationship text-xs text-muted-foreground md:px-control">
          <ArrowRight className="size-3 shrink-0" />
          <span className="text-left md:truncate">{channelProtocol}</span>
        </span>
      ) : null}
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
    ? formatUserAgentDisplay(item.user_agent, locale, item.agent)
    : {
        client: titleForLocale(locale, "未知", "Unknown"),
        platform: null,
      };
  return (
    <div className="grid min-w-0 gap-relationship md:grid-rows-[1.25rem_1.25rem] md:items-center">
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
        <dl className="grid w-max md:w-full cursor-default grid-cols-[auto_auto] gap-x-field gap-y-relationship whitespace-nowrap text-xs leading-4 md:gap-x-control">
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
    <dl className="grid w-max md:w-full grid-cols-[auto_auto] gap-x-field gap-y-relationship whitespace-nowrap text-xs leading-4 md:gap-x-control">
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
  onDeleteSelected,
}: Props) {
  const hasRunning = items.some(isRunning);
  const [now, setNow] = useState(() => Date.now());
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [deleteIds, setDeleteIds] = useState<number[]>([]);
  const selectedItems = items.filter((item) => selectedIds.includes(item.id));
  const selectedCancellableIds = selectedItems
    .filter(isCancellable)
    .map((item) => item.id);
  const selectedTerminalIds = selectedItems
    .filter((item) => !isRunning(item))
    .map((item) => item.id);
  const allSelected = items.length > 0 && selectedItems.length === items.length;
  useEffect(() => {
    if (!hasRunning) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasRunning]);

  return (
    <>
      <SelectionActionBar
        locale={locale}
        count={selectedItems.length}
        onClear={() => setSelectedIds([])}
        className="mb-control"
      >
        {selectedCancellableIds.length > 0 ? (
          <Button
            type="button"
            size="xs"
            variant="outline"
            className="h-7 gap-control border-destructive/30 bg-destructive/10 px-control text-xs text-destructive hover:bg-destructive/15"
            onClick={() => {
              onCancelSelected(selectedCancellableIds);
              setSelectedIds([]);
            }}
          >
            <X className="size-3" />
            {titleForLocale(locale, "取消运行中", "Cancel running")}
          </Button>
        ) : null}
        {selectedTerminalIds.length > 0 ? (
          <Button
            type="button"
            size="xs"
            variant="outline"
            className="h-7 gap-control border-destructive/30 bg-destructive/10 px-control text-xs text-destructive hover:bg-destructive/15"
            onClick={() => {
              setDeleteIds(selectedTerminalIds);
              setSelectedIds([]);
            }}
          >
            <Trash2 className="size-3" />
            {titleForLocale(locale, "删除已结束", "Delete finished")}
          </Button>
        ) : null}
      </SelectionActionBar>
      <ConfirmDeleteDialog
        open={deleteIds.length > 0}
        locale={locale}
        title={titleForLocale(locale, "删除请求日志", "Delete request logs")}
        description={titleForLocale(
          locale,
          `将永久删除 ${deleteIds.length} 条已结束请求日志。`,
          `Permanently delete ${deleteIds.length} finished request logs.`,
        )}
        isBusy={false}
        onOpenChange={(open) => {
          if (!open) setDeleteIds([]);
        }}
        onConfirm={() => {
          onDeleteSelected(deleteIds);
          setDeleteIds([]);
        }}
      />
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
              <div className="flex items-start gap-control">
                <span className="mt-relationship flex size-4 shrink-0 items-center justify-center">
                  <Checkbox
                    checked={selectedIds.includes(item.id)}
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
                  />
                </span>
                <button
                  type="button"
                  className="grid min-w-0 flex-1 gap-control text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  aria-haspopup="dialog"
                  aria-label={titleForLocale(
                    locale,
                    `查看请求日志 ${item.id}`,
                    `View request log ${item.id}`,
                  )}
                  onClick={(event) =>
                    onOpenDetail(item.id, event.currentTarget)
                  }
                >
                  <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-field">
                    <ModelCell item={item} locale={locale} />
                    <div className="grid justify-items-end gap-relationship text-[11px] text-muted-foreground">
                      <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                        #{item.id}
                      </span>
                      <span className="whitespace-nowrap tabular-nums">
                        {formatLogDateTime(item.created_at, locale, timeZone)}
                      </span>
                    </div>
                  </div>
                  <div className="grid min-w-0 grid-cols-[minmax(0,1.2fr)_minmax(8rem,1fr)] gap-x-field gap-y-control text-left [&>*]:min-w-0">
                    <div className="col-span-2 grid gap-relationship">
                      <div className="text-[11px] leading-3 text-muted-foreground">
                        <ChannelKeyHeading locale={locale} />
                      </div>
                      <ChannelKeyCell item={item} locale={locale} />
                    </div>
                    <div className="grid content-start gap-relationship">
                      <span className="text-[11px] leading-3 text-muted-foreground">
                        {titleForLocale(locale, "用户代理", "User-Agent")}
                      </span>
                      <UserAgentCell item={item} locale={locale} />
                    </div>
                    <div className="grid content-start gap-relationship">
                      <span className="text-[11px] leading-3 text-muted-foreground">
                        {titleForLocale(locale, "协议", "Protocol")}
                      </span>
                      <ProtocolSummaryCell item={item} locale={locale} />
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
              </div>
              {isCancellable(item) ? (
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
        <Table className="[&_td]:px-control [&_th]:px-control">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="min-w-[120px]">
                <div className="flex items-center gap-control">
                  <Checkbox
                    checked={allSelected}
                    onCheckedChange={(checked) =>
                      setSelectedIds(
                        checked ? items.map((item) => item.id) : [],
                      )
                    }
                    aria-label={titleForLocale(
                      locale,
                      "选择可取消请求",
                      "Select cancellable requests",
                    )}
                  />
                  {titleForLocale(locale, "请求", "Request")}
                </div>
              </TableHead>
              <TableHead className="min-w-[154px]">
                {titleForLocale(locale, "模型", "Model")}
              </TableHead>
              <TableHead className="min-w-[274px]">
                <ChannelKeyHeading locale={locale} />
              </TableHead>
              <TableHead className="min-w-[126px]">
                {titleForLocale(locale, "用户代理", "User-Agent")}
              </TableHead>
              <TableHead className="min-w-[154px]">
                {titleForLocale(locale, "协议", "Protocol")}
              </TableHead>
              <TableHead>{titleForLocale(locale, "耗时", "Latency")}</TableHead>
              <TableHead>
                {titleForLocale(locale, "用量与费用", "Usage & cost")}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading && items.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={7}
                  className="h-32 text-center text-muted-foreground"
                >
                  {titleForLocale(locale, "加载中...", "Loading...")}
                </TableCell>
              </TableRow>
            ) : null}
            {!loading && items.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell
                  colSpan={7}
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
                  <TableCell className="py-control">
                    <div className="grid min-w-0 gap-relationship">
                      <div className="flex min-w-0 items-center gap-control">
                        <span className="flex size-4 shrink-0 items-center justify-center">
                          <Checkbox
                            checked={selectedIds.includes(item.id)}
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
                        </span>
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
                      </div>
                      <div className="flex min-w-0 flex-wrap items-center gap-control text-[11px] text-muted-foreground">
                        <span className="whitespace-nowrap tabular-nums">
                          {formatLogDateTime(item.created_at, locale, timeZone)}
                        </span>
                      </div>
                    </div>
                  </TableCell>
                  <TableCell>
                    <ModelCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <ChannelKeyCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <UserAgentCell item={item} locale={locale} />
                  </TableCell>
                  <TableCell>
                    <ProtocolSummaryCell item={item} locale={locale} />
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
