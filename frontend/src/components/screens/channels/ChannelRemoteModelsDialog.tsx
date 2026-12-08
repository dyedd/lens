import { CloudDownload, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { AppDialogContent, Dialog } from "@/components/ui/Dialog";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/Table";
import { ToolbarSearchInput } from "@/components/ui/ToolbarSearchInput";
import { TruncatedTooltip } from "@/components/ui/Tooltip";
import type { ProtocolKind } from "@/lib/api/protocols";
import { PROTOCOL_LIST, protocolLabel } from "@/lib/protocols";
import { CredentialBadges } from "./CredentialBadges";
import { formatBaseUrlLabel } from "./channelDisplay";
import { modelSourceKey } from "./channelModels";
import type { Locale, PickerModelItem } from "./channelTypes";
import type {
  RemoteModelCatalog,
  RemoteModelItem,
} from "./useChannelModelPicker";

type CatalogFilter = "new" | "bound" | "all";
type CatalogRow = {
  name: string;
  status: "new" | "partial" | "bound";
  protocols: ProtocolKind[];
  sources: RemoteModelItem[];
};

type Props = {
  open: boolean;
  locale: Locale;
  channelName: string;
  loading: boolean;
  importing: boolean;
  onOpenChange: (open: boolean) => void;
  onLoad: (signal: AbortSignal) => Promise<RemoteModelCatalog | null>;
  onImport: (items: PickerModelItem[]) => void;
};

function statusLabel(status: CatalogRow["status"], locale: Locale) {
  if (status === "partial")
    return locale === "zh-CN" ? "部分已添加" : "Partly added";
  if (status === "bound") return locale === "zh-CN" ? "已添加" : "Added";
  return locale === "zh-CN" ? "未添加" : "Not added";
}

export function ChannelRemoteModelsDialog({
  open,
  locale,
  channelName,
  loading,
  importing,
  onOpenChange,
  onLoad,
  onImport,
}: Props) {
  const [catalog, setCatalog] = useState<RemoteModelCatalog | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<CatalogFilter>("new");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const onLoadRef = useRef(onLoad);
  onLoadRef.current = onLoad;
  const loadController = useRef<AbortController | null>(null);
  const loadCatalog = useCallback(async () => {
    loadController.current?.abort();
    const controller = new AbortController();
    loadController.current = controller;
    const result = await onLoadRef.current(controller.signal);
    if (!controller.signal.aborted && result) {
      setCatalog(result);
      const availableNames = new Set(
        result.items.map((item) => item.model_name),
      );
      setSelected(
        (current) =>
          new Set([...current].filter((name) => availableNames.has(name))),
      );
    }
  }, []);

  useEffect(() => {
    if (!open) {
      setCatalog(null);
      setQuery("");
      setFilter("new");
      setSelected(new Set());
      return;
    }
    void loadCatalog();
    return () => loadController.current?.abort();
  }, [open, loadCatalog]);

  const rows = useMemo<CatalogRow[]>(() => {
    if (!catalog) return [];
    const sourcesByName = Map.groupBy(catalog.items, (item) => item.model_name);
    return Array.from(sourcesByName, ([name, sources]): CatalogRow => {
      const protocolSet = new Set(sources.map((source) => source.protocol));
      const boundCount = sources.filter((source) =>
        catalog.boundSources.has(modelSourceKey(source)),
      ).length;
      return {
        name,
        status:
          boundCount === sources.length
            ? "bound"
            : boundCount > 0
              ? "partial"
              : "new",
        protocols: PROTOCOL_LIST.filter((protocol) =>
          protocolSet.has(protocol),
        ),
        sources,
      };
    });
  }, [catalog]);
  const counts = useMemo(() => {
    const result = { new: 0, bound: 0, all: rows.length };
    for (const row of rows)
      result[row.status === "bound" ? "bound" : "new"] += 1;
    return result;
  }, [rows]);
  const visibleRows = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return rows
      .filter(
        (row) =>
          (filter === "all" ||
            (filter === "bound"
              ? row.status === "bound"
              : row.status !== "bound")) &&
          (!keyword ||
            row.name.toLowerCase().includes(keyword) ||
            row.protocols.some((protocol) =>
              protocolLabel(protocol, locale).toLowerCase().includes(keyword),
            )),
      )
      .sort((left, right) => left.name.localeCompare(right.name));
  }, [filter, locale, query, rows]);
  const selectableNames = visibleRows.map((row) => row.name);
  const allSelected =
    selectableNames.length > 0 &&
    selectableNames.every((name) => selected.has(name));
  const someSelected = selectableNames.some((name) => selected.has(name));
  const selectedCount = rows.filter((row) => selected.has(row.name)).length;

  function toggleName(name: string, checked: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(name);
      else next.delete(name);
      return next;
    });
  }

  function importSelected() {
    const selectedNames = new Set(
      rows.filter((row) => selected.has(row.name)).map((row) => row.name),
    );
    if (!selectedNames.size) return;
    const items = (catalog?.items ?? []).filter((item) =>
      selectedNames.has(item.model_name),
    );
    onImport(items);
    toast.success(
      locale === "zh-CN"
        ? `已加入 ${selectedNames.size} 个模型，保存后生效。`
        : `Added ${selectedNames.size} models; save to apply.`,
    );
    onOpenChange(false);
  }

  const filterLabel = (zh: string, en: string, count: number) => {
    const label = locale === "zh-CN" ? zh : en;
    return count > 0 ? `${label} (${count})` : label;
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <AppDialogContent
        className="sm:max-w-4xl"
        title={
          locale === "zh-CN"
            ? `获取模型列表 · ${channelName}`
            : `Fetch model list · ${channelName}`
        }
        footer={
          <>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              {locale === "zh-CN" ? "取消" : "Cancel"}
            </Button>
            <Button
              type="button"
              size="sm"
              className="tabular-nums"
              disabled={loading || importing || selectedCount === 0}
              onClick={importSelected}
            >
              {importing ? (
                <RefreshCw className="size-3.5 animate-spin" />
              ) : (
                <CloudDownload className="size-3.5" />
              )}
              {importing
                ? locale === "zh-CN"
                  ? "后台识别中..."
                  : "Detecting in background..."
                : locale === "zh-CN"
                  ? `加入所选 ${selectedCount}`
                  : `Add selected ${selectedCount}`}
            </Button>
          </>
        }
      >
        <div className="grid gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <SegmentedControl
              value={filter}
              onValueChange={setFilter}
              className="tabular-nums"
              options={[
                {
                  value: "new",
                  label: filterLabel("未添加", "New", counts.new),
                },
                {
                  value: "bound",
                  label: filterLabel("已添加", "Added", counts.bound),
                },
                { value: "all", label: filterLabel("全部", "All", counts.all) },
              ]}
            />
            <div className="flex min-w-0 flex-1 items-center gap-2 sm:flex-initial">
              <ToolbarSearchInput
                value={query}
                onChange={setQuery}
                onClear={() => setQuery("")}
                clearLabel={locale === "zh-CN" ? "清除搜索" : "Clear search"}
                placeholder={
                  locale === "zh-CN"
                    ? "搜索模型名或协议..."
                    : "Search model name or protocol..."
                }
                className="max-w-none min-w-40 flex-1 sm:w-56"
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 shrink-0 text-muted-foreground hover:text-foreground"
                disabled={loading}
                onClick={() => void loadCatalog()}
              >
                <RefreshCw
                  className={loading ? "size-3.5 animate-spin" : "size-3.5"}
                />
                {locale === "zh-CN" ? "重新获取" : "Reload"}
              </Button>
            </div>
          </div>
          <div className="max-h-[min(52vh,480px)] overflow-y-auto">
            <Table className="min-w-[680px] table-fixed">
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-[44px]">
                    <Checkbox
                      checked={
                        allSelected
                          ? true
                          : someSelected
                            ? "indeterminate"
                            : false
                      }
                      disabled={!selectableNames.length}
                      onCheckedChange={(checked) =>
                        setSelected((current) => {
                          const next = new Set(current);
                          for (const name of selectableNames) {
                            if (checked === true) next.add(name);
                            else next.delete(name);
                          }
                          return next;
                        })
                      }
                      aria-label={
                        locale === "zh-CN"
                          ? "全选筛选结果"
                          : "Select filtered models"
                      }
                    />
                  </TableHead>
                  <TableHead>
                    {locale === "zh-CN" ? "模型名（上游）" : "Upstream model"}
                  </TableHead>
                  <TableHead className="w-[144px]">
                    {locale === "zh-CN" ? "API Key" : "Keys"}
                  </TableHead>
                  <TableHead className="w-[176px]">
                    {locale === "zh-CN" ? "上游协议" : "Protocol"}
                  </TableHead>
                  <TableHead className="w-[96px]">
                    {locale === "zh-CN" ? "状态" : "Status"}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visibleRows.length === 0 ? (
                  <TableRow className="hover:bg-transparent">
                    <TableCell
                      colSpan={5}
                      className="h-24 text-center text-muted-foreground"
                    >
                      {loading
                        ? locale === "zh-CN"
                          ? "正在获取模型列表..."
                          : "Fetching model list..."
                        : locale === "zh-CN"
                          ? "没有匹配的模型"
                          : "No matching models"}
                    </TableCell>
                  </TableRow>
                ) : (
                  visibleRows.map((row) => {
                    const protocolsText = row.protocols
                      .map((protocol) => protocolLabel(protocol, locale))
                      .join(", ");
                    return (
                      <TableRow key={row.name}>
                        <TableCell className="w-[44px]">
                          <Checkbox
                            checked={selected.has(row.name)}
                            onCheckedChange={(checked) =>
                              toggleName(row.name, checked === true)
                            }
                            aria-label={row.name}
                          />
                        </TableCell>
                        <TableCell className="py-1.5 font-mono text-[13px] font-medium text-foreground">
                          <TruncatedTooltip
                            content={row.name}
                            contentClassName="z-[110] max-w-sm break-all"
                          >
                            <span className="block truncate">{row.name}</span>
                          </TruncatedTooltip>
                        </TableCell>
                        <TableCell className="w-[144px] py-1.5">
                          <CredentialBadges
                            keys={[
                              ...new Map(
                                row.sources.map((source) => [
                                  source.credential_id,
                                  {
                                    id: source.credential_id,
                                    label: source.credentialName,
                                  },
                                ]),
                              ).values(),
                            ]}
                            totalCount={catalog?.credentialCount ?? 0}
                            details={row.sources.map(
                              (source) =>
                                `${source.credentialTitle} · ${formatBaseUrlLabel(source.baseUrl)} · ${protocolLabel(source.protocol, locale)}`,
                            )}
                            locale={locale}
                          />
                        </TableCell>
                        <TableCell className="w-[176px] py-1.5 text-xs text-foreground">
                          <TruncatedTooltip
                            content={protocolsText}
                            contentClassName="z-[110] max-w-sm break-words"
                          >
                            <span className="block truncate">
                              {protocolsText || "—"}
                            </span>
                          </TruncatedTooltip>
                        </TableCell>
                        <TableCell className="w-[96px] text-xs text-muted-foreground">
                          {statusLabel(row.status, locale)}
                        </TableCell>
                      </TableRow>
                    );
                  })
                )}
              </TableBody>
            </Table>
          </div>
        </div>
      </AppDialogContent>
    </Dialog>
  );
}
