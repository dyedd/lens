import { ArrowDownUp, Check, Funnel, RefreshCw, Trash2, X } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/shell/PageHeader";
import { Button } from "@/components/ui/Button";
import { ConfirmDeleteDialog } from "@/components/ui/ConfirmDeleteDialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/DropdownMenu";
import { FilterPillGroup } from "@/components/ui/FilterPillGroup";
import { TablePagination } from "@/components/ui/Pagination";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/Popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/Select";
import { ToolbarSearchInput } from "@/components/ui/ToolbarSearchInput";
import type { ProtocolKind } from "@/lib/api/protocols";
import type {
  RequestLogFilterOption,
  RequestLogItem,
} from "@/lib/api/requests";
import { cn } from "@/lib/classNames";
import type { Locale } from "@/lib/I18nContext";
import { titleForLocale } from "@/lib/I18nContext";
import type { ModelPrefixOption, SelectedModelPrefix } from "@/lib/modelPrefix";
import { protocolOptions } from "@/lib/protocols";
import {
  TIME_RANGE_OPTIONS,
  type TimeRange,
} from "../overview/overviewMetrics";
import { RequestsTable } from "./RequestsTable";
import {
  channelFilterOptionLabel,
  gatewayKeyFilterOptionLabel,
  isPrivacyFilter,
  isRequestLogAgent,
  PAGE_SIZE_OPTIONS,
  type PrivacyFilter,
  type RequestLogAgent,
  type SortMode,
  type StatusFilter,
} from "./requestView";

type Props = {
  locale: Locale;
  items: RequestLogItem[];
  loading: boolean;
  fetching: boolean;
  keyword: string;
  statusFilter: StatusFilter;
  protocolFilter: "all" | ProtocolKind;
  privacyFilter: PrivacyFilter;
  period: TimeRange;
  model: string | null;
  agent: RequestLogAgent | null;
  channelFilter: string;
  channelOptions: RequestLogFilterOption[];
  selectedGatewayKeyId: string;
  gatewayKeyOptions: RequestLogFilterOption[];
  showGatewayKeyFilter: boolean;
  modelPrefixOptions: ModelPrefixOption[];
  effectiveModelPrefix: SelectedModelPrefix;
  sortMode: SortMode;
  activeFilterCount: number;
  clearingLogs: boolean;
  timeZone: string;
  page: number;
  pageSize: (typeof PAGE_SIZE_OPTIONS)[number];
  total: number;
  totalPages: number;
  onKeywordChange: (value: string) => void;
  onStatusChange: (value: StatusFilter) => void;
  onProtocolChange: (value: "all" | ProtocolKind) => void;
  onPrivacyChange: (value: PrivacyFilter) => void;
  onPeriodChange: (value: TimeRange) => void;
  onAgentChange: (value: RequestLogAgent | null) => void;
  onClearModel: () => void;
  onChannelChange: (value: string) => void;
  onGatewayKeyChange: (value: string) => void;
  onModelPrefixChange: (value: SelectedModelPrefix) => void;
  onSortChange: (value: SortMode) => void;
  onReset: () => void;
  onFiltersOpenChange: (open: boolean) => void;
  onRefresh: () => void;
  onClear: () => void;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: (typeof PAGE_SIZE_OPTIONS)[number]) => void;
  onOpenDetail: (id: number, trigger: HTMLButtonElement | null) => void;
  onCancel: (id: number) => void;
  cancellingId?: number;
  onCancelSelected: (ids: number[]) => void;
  onDeleteSelected: (ids: number[]) => void;
};

export function RequestsOverview({
  locale,
  items,
  loading,
  fetching,
  keyword,
  statusFilter,
  protocolFilter,
  privacyFilter,
  period,
  model,
  agent,
  channelFilter,
  channelOptions,
  selectedGatewayKeyId,
  gatewayKeyOptions,
  showGatewayKeyFilter,
  modelPrefixOptions,
  effectiveModelPrefix,
  sortMode,
  activeFilterCount,
  clearingLogs,
  timeZone,
  page,
  pageSize,
  total,
  totalPages,
  onKeywordChange,
  onStatusChange,
  onProtocolChange,
  onPrivacyChange,
  onPeriodChange,
  onAgentChange,
  onClearModel,
  onChannelChange,
  onGatewayKeyChange,
  onModelPrefixChange,
  onSortChange,
  onReset,
  onFiltersOpenChange,
  onRefresh,
  onClear,
  onPageChange,
  onPageSizeChange,
  onOpenDetail,
  onCancel,
  cancellingId,
  onCancelSelected,
  onDeleteSelected,
}: Props) {
  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const displayPage = page + 1;
  const familyOptions = modelPrefixOptions.filter(
    (option) => option.key !== "all",
  );
  const sortOptions: Array<{ value: SortMode; label: string }> = [
    {
      value: "latest",
      label: titleForLocale(locale, "最新优先", "Latest first"),
    },
    {
      value: "cost",
      label: titleForLocale(locale, "成本最高", "Highest cost"),
    },
    {
      value: "latency",
      label: titleForLocale(locale, "耗时优先", "Longest latency"),
    },
    {
      value: "tokens",
      label: titleForLocale(locale, "Token 优先", "Most tokens"),
    },
  ];
  const emptyLabel = activeFilterCount
    ? titleForLocale(
        locale,
        "当前筛选条件下没有匹配的请求日志。",
        "No request logs match the current filters.",
      )
    : titleForLocale(locale, "暂无请求日志。", "No request logs yet.");
  const searchPlaceholder = titleForLocale(
    locale,
    "搜索模型、渠道、网关密钥或错误信息...",
    "Search model, channel, key, or error...",
  );

  const secondaryFilterCount =
    Number(protocolFilter !== "all") +
    Number(privacyFilter !== "all") +
    Number(period !== "0") +
    Number(model !== null) +
    Number(agent !== null) +
    Number(channelFilter !== "all") +
    Number(showGatewayKeyFilter && selectedGatewayKeyId !== "all") +
    Number(effectiveModelPrefix !== "all");
  const overviewFilters = [
    period !== "0"
      ? {
          id: "period",
          label:
            TIME_RANGE_OPTIONS.find((option) => option.value === period)?.[
              locale === "zh-CN" ? "zhLabel" : "enLabel"
            ] ?? period,
          clear: () => onPeriodChange("0"),
        }
      : null,
    model !== null
      ? {
          id: "model",
          label: model
            ? `${titleForLocale(locale, "模型", "Model")}: ${model}`
            : titleForLocale(locale, "未知模型", "Unknown model"),
          clear: onClearModel,
        }
      : null,
    agent
      ? {
          id: "agent",
          label: `${titleForLocale(locale, "客户端", "Client")}: ${
            {
              codex: "Codex",
              agy: "AGY",
              claude_code: "Claude Code",
              other: titleForLocale(locale, "其他", "Other"),
              unknown: titleForLocale(locale, "未知", "Unknown"),
            }[agent]
          }`,
          clear: () => onAgentChange(null),
        }
      : null,
  ].filter((filter) => filter !== null);

  return (
    <div className="space-y-section pb-10">
      <PageHeader
        title={titleForLocale(locale, "请求日志", "Request Logs")}
        actions={
          <>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="text-muted-foreground hover:text-foreground"
              onClick={onRefresh}
              disabled={fetching}
              aria-label={titleForLocale(locale, "刷新", "Refresh")}
            >
              <RefreshCw
                className={cn("size-3.5", fetching && "animate-spin")}
              />
              {titleForLocale(locale, "刷新", "Refresh")}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="text-muted-foreground hover:text-destructive"
              disabled={clearingLogs}
              onClick={() => setClearDialogOpen(true)}
            >
              <Trash2 className="size-3.5" />
              {clearingLogs
                ? titleForLocale(locale, "清空中...", "Clearing...")
                : titleForLocale(locale, "清空日志", "Clear logs")}
            </Button>
          </>
        }
      />

      <section className="flex flex-wrap items-center justify-between gap-field">
        <div className="flex flex-wrap items-center gap-control">
          <FilterPillGroup
            value={statusFilter}
            ariaLabel={titleForLocale(locale, "请求状态筛选", "Request status")}
            onValueChange={(value) => onStatusChange(value as StatusFilter)}
            options={[
              { value: "all", label: titleForLocale(locale, "全部", "All") },
              {
                value: "running",
                label: titleForLocale(locale, "进行中", "Running"),
              },
              {
                value: "success",
                label: titleForLocale(locale, "成功", "Success"),
              },
              {
                value: "failed",
                label: titleForLocale(locale, "失败", "Failed"),
              },
              {
                value: "cancelled",
                label: titleForLocale(locale, "已取消", "Cancelled"),
              },
            ]}
          />

          <Popover onOpenChange={onFiltersOpenChange}>
            <PopoverTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 px-control text-[13px] font-medium text-muted-foreground hover:text-foreground"
                aria-label={titleForLocale(locale, "筛选", "Filter")}
              >
                <Funnel className="size-3.5" />
                <span>{titleForLocale(locale, "更多条件", "Dimensions")}</span>
                {secondaryFilterCount ? (
                  <span className="text-xs tabular-nums text-foreground">
                    {secondaryFilterCount}
                  </span>
                ) : null}
              </Button>
            </PopoverTrigger>
            <PopoverContent
              align="start"
              className="max-h-[80vh] w-[260px] overflow-y-auto p-control"
            >
              <div className="space-y-control">
                <div className="space-y-relationship">
                  <p className="px-relationship text-xs text-muted-foreground">
                    {titleForLocale(locale, "时间范围", "Period")}
                  </p>
                  <Select
                    value={period}
                    onValueChange={(value) => {
                      const option = TIME_RANGE_OPTIONS.find(
                        (candidate) => candidate.value === value,
                      );
                      if (option) onPeriodChange(option.value);
                    }}
                  >
                    <SelectTrigger className="h-7 px-control text-muted-foreground">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {TIME_RANGE_OPTIONS.map((option) => (
                        <SelectItem key={option.value} value={option.value}>
                          {locale === "zh-CN" ? option.zhLabel : option.enLabel}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-relationship">
                  <p className="px-relationship text-xs text-muted-foreground">
                    {titleForLocale(locale, "协议", "Protocol")}
                  </p>
                  <Select
                    value={protocolFilter}
                    onValueChange={(value) =>
                      onProtocolChange(value as "all" | ProtocolKind)
                    }
                  >
                    <SelectTrigger className="h-7 px-control text-muted-foreground">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">
                        {titleForLocale(locale, "全部协议", "All protocols")}
                      </SelectItem>
                      {protocolOptions(locale).map((option) => (
                        <SelectItem key={option.value} value={option.value}>
                          {option.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-relationship">
                  <p className="px-relationship text-xs text-muted-foreground">
                    {titleForLocale(locale, "隐私处理", "Privacy")}
                  </p>
                  <Select
                    value={privacyFilter}
                    onValueChange={(value) => {
                      if (isPrivacyFilter(value)) onPrivacyChange(value);
                    }}
                  >
                    <SelectTrigger className="h-7 px-control text-muted-foreground">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">
                        {titleForLocale(locale, "全部", "All")}
                      </SelectItem>
                      <SelectItem value="handled">
                        {titleForLocale(locale, "有处理记录", "Handled")}
                      </SelectItem>
                      <SelectItem value="blocked">
                        {titleForLocale(locale, "已拦截", "Blocked")}
                      </SelectItem>
                      <SelectItem value="masked">
                        {titleForLocale(locale, "已脱敏", "Masked")}
                      </SelectItem>
                      <SelectItem value="failed_masked">
                        {titleForLocale(
                          locale,
                          "失败且已脱敏",
                          "Failed and masked",
                        )}
                      </SelectItem>
                      <SelectItem value="warned">
                        {titleForLocale(locale, "仅告警", "Warned")}
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-relationship">
                  <p className="px-relationship text-xs text-muted-foreground">
                    {titleForLocale(locale, "客户端", "Client")}
                  </p>
                  <Select
                    value={agent ?? "all"}
                    onValueChange={(value) =>
                      onAgentChange(
                        value === "all"
                          ? null
                          : isRequestLogAgent(value)
                            ? value
                            : null,
                      )
                    }
                  >
                    <SelectTrigger className="h-7 px-control text-muted-foreground">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">
                        {titleForLocale(locale, "全部客户端", "All clients")}
                      </SelectItem>
                      <SelectItem value="codex">Codex</SelectItem>
                      <SelectItem value="agy">AGY</SelectItem>
                      <SelectItem value="claude_code">Claude Code</SelectItem>
                      <SelectItem value="other">
                        {titleForLocale(locale, "其他", "Other")}
                      </SelectItem>
                      <SelectItem value="unknown">
                        {titleForLocale(locale, "未知", "Unknown")}
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-relationship">
                  <p className="px-relationship text-xs text-muted-foreground">
                    {titleForLocale(locale, "渠道", "Channel")}
                  </p>
                  <Select value={channelFilter} onValueChange={onChannelChange}>
                    <SelectTrigger className="h-7 px-control text-muted-foreground">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">
                        {titleForLocale(locale, "全部渠道", "All channels")}
                      </SelectItem>
                      {channelOptions.map((channel) => (
                        <SelectItem key={channel.id} value={channel.id}>
                          {channelFilterOptionLabel(channel, locale)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                {showGatewayKeyFilter ? (
                  <div className="space-y-relationship">
                    <p className="px-relationship text-xs text-muted-foreground">
                      {titleForLocale(locale, "网关密钥", "Gateway key")}
                    </p>
                    <Select
                      value={selectedGatewayKeyId}
                      onValueChange={onGatewayKeyChange}
                    >
                      <SelectTrigger className="h-7 px-control text-muted-foreground">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">
                          {titleForLocale(
                            locale,
                            "全部网关密钥",
                            "All gateway keys",
                          )}
                        </SelectItem>
                        {gatewayKeyOptions.map((item) => (
                          <SelectItem key={item.id} value={item.id}>
                            {gatewayKeyFilterOptionLabel(item, locale)}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ) : null}
                {familyOptions.length ? (
                  <div className="space-y-relationship">
                    <p className="px-relationship text-xs text-muted-foreground">
                      {titleForLocale(locale, "厂商", "Family")}
                    </p>
                    <Select
                      value={effectiveModelPrefix}
                      onValueChange={onModelPrefixChange}
                    >
                      <SelectTrigger className="h-7 px-control text-muted-foreground">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">
                          {titleForLocale(locale, "全部厂商", "All families")}
                        </SelectItem>
                        {familyOptions.map((option) => (
                          <SelectItem key={option.key} value={option.key}>
                            {option.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ) : null}
                {activeFilterCount ? (
                  <div className="flex justify-end border-t border-border/60 pt-control">
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-7 px-control text-xs shadow-none"
                      onClick={onReset}
                    >
                      {titleForLocale(locale, "清空", "Clear")}
                    </Button>
                  </div>
                ) : null}
              </div>
            </PopoverContent>
          </Popover>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 px-control text-[13px] font-medium text-muted-foreground hover:text-foreground"
                aria-label={titleForLocale(locale, "排序", "Sort")}
              >
                <ArrowDownUp className="size-3.5" />
                <span>
                  {sortOptions.find((o) => o.value === sortMode)?.label ??
                    titleForLocale(locale, "排序", "Sort")}
                </span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-40 p-control">
              {sortOptions.map((option) => (
                <DropdownMenuItem
                  key={option.value}
                  className="h-7 gap-control px-control py-0 text-xs"
                  onSelect={() => onSortChange(option.value)}
                >
                  <span className="flex-1 truncate">{option.label}</span>
                  {sortMode === option.value ? (
                    <Check className="size-3.5 text-muted-foreground" />
                  ) : null}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>

          {activeFilterCount > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-8 px-control text-xs text-muted-foreground"
              onClick={onReset}
            >
              {titleForLocale(locale, "重置", "Reset")}
            </Button>
          ) : null}
        </div>

        <ToolbarSearchInput
          value={keyword}
          onChange={onKeywordChange}
          onClear={() => onKeywordChange("")}
          placeholder={searchPlaceholder}
          clearLabel={titleForLocale(locale, "清除搜索", "Clear search")}
          className="w-full sm:w-72"
        />
      </section>

      {overviewFilters.length > 0 ? (
        <ul className="flex list-none flex-wrap items-center gap-control">
          {overviewFilters.map((filter) => (
            <li key={filter.id}>
              <Button
                type="button"
                size="xs"
                variant="outline"
                className="h-7 gap-control px-control text-xs font-normal"
                aria-label={titleForLocale(
                  locale,
                  `移除${filter.label}`,
                  `Remove ${filter.label}`,
                )}
                onClick={filter.clear}
              >
                <span className="max-w-56 truncate">{filter.label}</span>
                <X className="size-3" />
              </Button>
            </li>
          ))}
        </ul>
      ) : null}

      <RequestsTable
        locale={locale}
        items={items}
        loading={loading}
        emptyLabel={emptyLabel}
        timeZone={timeZone}
        onOpenDetail={onOpenDetail}
        onCancel={onCancel}
        cancellingId={cancellingId}
        onCancelSelected={onCancelSelected}
        onDeleteSelected={onDeleteSelected}
      />

      <ConfirmDeleteDialog
        open={clearDialogOpen}
        locale={locale}
        title={titleForLocale(locale, "清空请求日志", "Clear request logs")}
        description={titleForLocale(
          locale,
          "将永久删除全部请求日志。",
          "Permanently delete all request logs.",
        )}
        isBusy={clearingLogs}
        onOpenChange={setClearDialogOpen}
        onConfirm={() => {
          onClear();
          setClearDialogOpen(false);
        }}
      />
      <TablePagination
        locale={locale}
        total={total}
        page={displayPage}
        pageCount={totalPages}
        pageSize={pageSize}
        pageSizeOptions={PAGE_SIZE_OPTIONS}
        onPageChange={(nextPage) => onPageChange(nextPage - 1)}
        onPageSizeChange={(size) =>
          onPageSizeChange(size as (typeof PAGE_SIZE_OPTIONS)[number])
        }
        loading={loading}
      />
    </div>
  );
}
