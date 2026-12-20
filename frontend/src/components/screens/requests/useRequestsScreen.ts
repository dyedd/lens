import {
  keepPreviousData,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useDeferredValue, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { toast } from "sonner";
import type { PAGE_SIZE_OPTIONS } from "@/components/ui/Pagination";
import { useAppTimeZone } from "@/hooks/useAppTimeZone";
import { apiFetch, getApiErrorMessage } from "@/lib/api/client";
import { OVERVIEW_DAILY_QUERY_KEY } from "@/lib/api/overview";
import type { ProtocolKind } from "@/lib/api/protocols";
import {
  deleteRequestLogs,
  requestLogDetail,
  requestLogFilterOptions,
  requestLogPage,
} from "@/lib/api/requests";
import { requestSettings } from "@/lib/api/settings";
import { titleForLocale, useI18n } from "@/lib/I18nContext";
import {
  buildModelPrefixOptions,
  resolveEffectiveModelPrefix,
  type SelectedModelPrefix,
} from "@/lib/modelPrefix";

import {
  filterOptionsWithSelected,
  isRequestLogAgent,
  isTimeRange,
  type PrivacyFilter,
  parseRelayLogBodyEnabled,
  REQUEST_LOG_DETAIL_GC_TIME,
  type RequestLogAgent,
  type SortMode,
  type StatusFilter,
} from "./requestView";

export function useRequestsScreen() {
  const queryClient = useQueryClient();
  const { locale } = useI18n();
  const timeZone = useAppTimeZone();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedStatus = searchParams.get("status");
  const requestedChannel = searchParams.get("channel");
  const requestedDays = searchParams.get("days");
  const period = isTimeRange(requestedDays) ? requestedDays : "0";
  const model = searchParams.get("upstream_model");
  const requestedAgent = searchParams.get("agent");
  const agent = isRequestLogAgent(requestedAgent) ? requestedAgent : null;
  const [detailId, setDetailId] = useState<number | null>(null);
  const [showBackToTop, setShowBackToTop] = useState(false);
  const queryString = searchParams.toString();
  const [pagination, setPagination] = useState({ queryString, page: 0 });
  const page = pagination.queryString === queryString ? pagination.page : 0;
  function setPage(value: number) {
    setPagination({ queryString, page: value });
  }
  const [pageSize, setPageSize] =
    useState<(typeof PAGE_SIZE_OPTIONS)[number]>(25);
  const [selectedModelPrefix, setSelectedModelPrefix] =
    useState<SelectedModelPrefix>("all");
  const statusFilter: StatusFilter =
    requestedStatus === "running" ||
    requestedStatus === "cancelled" ||
    requestedStatus === "failed" ||
    requestedStatus === "success"
      ? requestedStatus
      : "all";
  const [protocolFilter, setProtocolFilter] = useState<"all" | ProtocolKind>(
    "all",
  );
  const channelFilter = requestedChannel || "all";
  const [selectedGatewayKeyId, setSelectedGatewayKeyId] = useState("all");
  const [sortMode, setSortMode] = useState<SortMode>("latest");
  const [privacyFilter, setPrivacyFilter] = useState<PrivacyFilter>("all");
  const [keyword, setKeyword] = useState("");
  const [clearingLogs, setClearingLogs] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const deferredKeyword = useDeferredValue(keyword.trim());
  const gatewayKeyId =
    selectedGatewayKeyId === "all" ? null : selectedGatewayKeyId;
  const status = statusFilter === "all" ? null : statusFilter;
  const protocol = protocolFilter === "all" ? null : protocolFilter;
  const channel = channelFilter === "all" ? null : channelFilter;
  const filterParams = useMemo(() => {
    const params = new URLSearchParams();
    if (selectedModelPrefix !== "all")
      params.set("model_prefix", selectedModelPrefix);
    if (status) params.set("status", status);
    if (privacyFilter !== "all") params.set("privacy", privacyFilter);
    if (protocol) params.set("protocol", protocol);
    if (channel) params.set("channel", channel);
    if (gatewayKeyId) params.set("gateway_key_id", gatewayKeyId);
    if (deferredKeyword) params.set("keyword", deferredKeyword);
    if (period !== "0") params.set("days", period);
    if (model !== null) params.set("upstream_model", model);
    if (agent !== null) params.set("agent", agent);
    return params;
  }, [
    channel,
    deferredKeyword,
    gatewayKeyId,
    privacyFilter,
    protocol,
    selectedModelPrefix,
    status,
    period,
    model,
    agent,
  ]);
  const logsQuery = useQuery({
    queryKey: [
      "request-logs",
      filterParams.toString(),
      page,
      pageSize,
      sortMode,
    ],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams(filterParams);
      params.set("limit", String(pageSize));
      params.set("offset", String(page * pageSize));
      params.set("include_filter_options", "false");
      if (sortMode !== "latest") params.set("sort", sortMode);
      return requestLogPage(params, signal);
    },
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      page === 0 ||
      query.state.data?.items.some(
        (item) =>
          item.lifecycle_status === "connecting" ||
          item.lifecycle_status === "streaming",
      )
        ? 5000
        : false,
  });
  const filterOptions = useQuery({
    queryKey: ["request-log-filter-options", filterParams.toString()],
    queryFn: ({ signal }) => requestLogFilterOptions(filterParams, signal),
    enabled: filtersOpen || selectedModelPrefix !== "all",
    staleTime: 30_000,
  });
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: ({ signal }) => requestSettings({ signal }),
    staleTime: 60_000,
  });
  const relayLogBodyEnabled = parseRelayLogBodyEnabled(settingsQuery.data);
  const detailQuery = useQuery({
    queryKey: ["request-log-detail", detailId],
    queryFn:
      detailId === null
        ? skipToken
        : ({ signal }) => requestLogDetail(detailId, signal),
    staleTime: 60_000,
    gcTime: REQUEST_LOG_DETAIL_GC_TIME,
    refetchInterval: (query) =>
      query.state.data?.lifecycle_status === "connecting" ||
      query.state.data?.lifecycle_status === "streaming"
        ? 2000
        : false,
  });
  const cancelRequest = useMutation({
    mutationFn: (id: number) =>
      apiFetch(`/admin/request-logs/${id}/cancel`, { method: "POST" }),
    onSuccess: () => {
      toast.success(
        titleForLocale(locale, "已发送取消请求", "Cancellation requested"),
      );
    },
    onError: (error) => {
      toast.error(
        getApiErrorMessage(
          error,
          titleForLocale(locale, "取消请求失败", "Failed to cancel request"),
        ),
      );
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ["request-logs"] }),
        queryClient.invalidateQueries({ queryKey: ["request-log-detail"] }),
      ]),
  });
  const deleteSelectedRequestLogs = useMutation({
    mutationFn: (ids: number[]) => deleteRequestLogs(ids),
    onSuccess: () => {
      toast.success(
        titleForLocale(locale, "请求日志已删除", "Request logs deleted"),
      );
    },
    onError: (error) => {
      toast.error(
        getApiErrorMessage(
          error,
          titleForLocale(
            locale,
            "删除请求日志失败",
            "Failed to delete request logs",
          ),
        ),
      );
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ["request-logs"] }),
        queryClient.invalidateQueries({
          queryKey: ["request-log-filter-options"],
        }),
        queryClient.invalidateQueries({ queryKey: ["overview-summary"] }),
        queryClient.invalidateQueries({ queryKey: OVERVIEW_DAILY_QUERY_KEY }),
        queryClient.invalidateQueries({ queryKey: ["overview-attribution"] }),
      ]),
  });
  const modelPrefixOptions = useMemo(
    () =>
      buildModelPrefixOptions(filterOptions.data?.model_names ?? [], locale),
    [filterOptions.data?.model_names, locale],
  );
  const effectiveModelPrefix = filterOptions.data
    ? resolveEffectiveModelPrefix(modelPrefixOptions, selectedModelPrefix)
    : selectedModelPrefix;
  const channelOptions = useMemo(
    () => filterOptionsWithSelected(filterOptions.data?.channels, channel),
    [channel, filterOptions.data?.channels],
  );
  const gatewayKeyOptions = useMemo(
    () =>
      filterOptionsWithSelected(filterOptions.data?.gateway_keys, gatewayKeyId),
    [filterOptions.data?.gateway_keys, gatewayKeyId],
  );
  const total = logsQuery.data?.total ?? 0;
  const totalPages = Math.max(Math.ceil(total / pageSize), 1);
  const activeFilterCount = [
    selectedModelPrefix !== "all",
    statusFilter !== "all",
    protocolFilter !== "all",
    privacyFilter !== "all",
    channelFilter !== "all",
    gatewayKeyId !== null,
    period !== "0",
    model !== null,
    agent !== null,
  ].filter(Boolean).length;
  useEffect(() => {
    if (selectedModelPrefix !== effectiveModelPrefix)
      setSelectedModelPrefix(effectiveModelPrefix);
  }, [effectiveModelPrefix, selectedModelPrefix]);
  useEffect(() => {
    if (page >= totalPages)
      setPagination({ queryString, page: totalPages - 1 });
  }, [page, totalPages, queryString]);
  useEffect(() => {
    if (!logsQuery.isError) return;
    toast.error(
      titleForLocale(locale, "请求日志加载失败", "Failed to load request logs"),
      {
        id: "request-logs-load-error",
        description:
          logsQuery.error instanceof Error
            ? logsQuery.error.message
            : titleForLocale(
                locale,
                "无法读取请求日志",
                "Unable to read request logs",
              ),
      },
    );
  }, [locale, logsQuery.error, logsQuery.isError]);
  useEffect(() => {
    if (!filterOptions.error) return;
    toast.error(
      titleForLocale(
        locale,
        "筛选选项加载失败",
        "Failed to load request filters",
      ),
      {
        id: "request-log-filters-load-error",
        description: filterOptions.error.message,
      },
    );
  }, [filterOptions.error, locale]);
  useEffect(() => {
    const scroller = document.getElementById("dashboard-content");
    if (!(scroller instanceof HTMLElement)) return;
    const scrollContainer: HTMLElement = scroller;

    function handleScroll() {
      const showButton = scrollContainer.scrollTop > 320;
      setShowBackToTop(showButton);
      if (
        !showButton &&
        document.activeElement ===
          document.getElementById("requests-back-to-top")
      ) {
        scrollContainer.focus({ preventScroll: true });
      }
    }
    handleScroll();
    scrollContainer.addEventListener("scroll", handleScroll, { passive: true });
    return () => scrollContainer.removeEventListener("scroll", handleScroll);
  }, []);
  function updateFilter(callback: () => void) {
    callback();
    setPage(0);
  }
  function updateQueryFilter(
    key: "days" | "upstream_model" | "agent" | "status" | "channel",
    value: string | null,
  ) {
    const nextParams = new URLSearchParams(searchParams);
    if (value === null) nextParams.delete(key);
    else nextParams.set(key, value);
    setPagination({ queryString: nextParams.toString(), page: 0 });
    setSearchParams(nextParams, { replace: true });
  }
  function resetFilters() {
    setSelectedModelPrefix("all");
    setProtocolFilter("all");
    setPrivacyFilter("all");
    setSelectedGatewayKeyId("all");
    setSearchParams({}, { replace: true });
    setPage(0);
  }
  function changePageSize(size: (typeof PAGE_SIZE_OPTIONS)[number]) {
    setPageSize(size);
    setPage(0);
  }
  async function refreshLogs() {
    await Promise.all([
      logsQuery.refetch(),
      queryClient.invalidateQueries({
        queryKey: ["request-log-filter-options"],
      }),
      detailId !== null ? detailQuery.refetch() : Promise.resolve(),
    ]);
  }
  function scrollBackToTop() {
    const scroller = document.getElementById("dashboard-content");
    if (!(scroller instanceof HTMLElement)) return;
    scroller.scrollTo({
      top: 0,
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth",
    });
  }
  async function clearRequestLogs() {
    setClearingLogs(true);
    try {
      await apiFetch("/admin/request-logs", { method: "DELETE" });
      setPage(0);
      setDetailId(null);
      await Promise.all(
        [
          ["request-logs"],
          ["request-log-filter-options"],
          ["overview-summary"],
          OVERVIEW_DAILY_QUERY_KEY,
          ["overview-attribution"],
          ["gateway-api-keys"],
        ].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      );
      toast.success(
        titleForLocale(locale, "请求日志已清空", "Request logs cleared"),
      );
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          titleForLocale(
            locale,
            "清空请求日志失败",
            "Failed to clear request logs",
          ),
        ),
      );
    } finally {
      setClearingLogs(false);
    }
  }
  return {
    activeFilterCount,
    cancelRequest,
    deleteSelectedRequestLogs,
    agent,
    period,
    model,
    clearModel: () => updateQueryFilter("upstream_model", null),
    changePageSize,
    channelFilter,
    channelOptions,
    clearRequestLogs,
    clearingLogs,
    detailId,
    detailQuery,
    setFiltersOpen,
    effectiveModelPrefix,
    gatewayKeyId,
    gatewayKeyOptions,
    keyword,
    locale,
    logsQuery,
    modelPrefixOptions,
    page,
    pageSize,
    protocolFilter,
    privacyFilter,
    refreshLogs,
    relayLogBodyEnabled,
    resetFilters,
    selectedGatewayKeyId,
    setChannelFilter: (value: string) =>
      updateQueryFilter("channel", value === "all" ? null : value),
    setDetailId,
    setKeyword,
    setPage,
    setProtocolFilter,
    setAgent: (value: RequestLogAgent | null) =>
      updateQueryFilter("agent", value),
    setPeriod: (value: string) =>
      updateQueryFilter("days", value === "0" ? null : value),
    setPrivacyFilter,
    setSelectedGatewayKeyId,
    setSelectedModelPrefix,
    setSortMode,
    setStatusFilter: (value: StatusFilter) =>
      updateQueryFilter("status", value === "all" ? null : value),
    showBackToTop,
    scrollBackToTop,
    sortMode,
    statusFilter,
    timeZone,
    total,
    totalPages,
    updateFilter,
  };
}
