import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LockKeyhole, Pencil, RefreshCw, Unlock } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";
import { PageHeader } from "@/components/shell/PageHeader";
import { Alert, AlertDescription } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/Dialog";
import { Field, FieldLabel } from "@/components/ui/Field";
import { FilterPillGroup } from "@/components/ui/FilterPillGroup";
import { Input } from "@/components/ui/Input";
import { TablePagination } from "@/components/ui/Pagination";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/Select";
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
import { useClientPagination } from "@/hooks/useClientPagination";
import { apiRequest, getApiErrorMessage } from "@/lib/api/client";
import type { ModelGroup } from "@/lib/api/groups";
import { type Locale, useI18n } from "@/lib/I18nContext";
import { getModelGroupAvatar } from "@/lib/ModelIcons";
import { formatMoney } from "./groups/modelGroupFormatting";

type ModelPrice = Pick<
  ModelGroup,
  | "pricing_mode"
  | "manual_override"
  | "input_price_per_million"
  | "image_input_price_per_million"
  | "output_price_per_million"
  | "cache_read_price_per_million"
  | "cache_write_price_per_million"
  | "image_price_per_image"
> & {
  model_key: string;
  protocols: ModelGroup["client_protocols"];
};
type BillingMode = ModelPrice["pricing_mode"];
type PriceField = {
  key: keyof Pick<
    ModelGroup,
    | "input_price_per_million"
    | "image_input_price_per_million"
    | "output_price_per_million"
    | "cache_read_price_per_million"
    | "cache_write_price_per_million"
    | "image_price_per_image"
  >;
  zh: string;
  en: string;
  modes: readonly BillingMode[];
  requiresImageMember?: boolean;
};

const PRICE_FIELDS: PriceField[] = [
  {
    key: "input_price_per_million",
    zh: "输入",
    en: "Input",
    modes: ["tokens"],
  },
  {
    key: "image_input_price_per_million",
    zh: "图片输入",
    en: "Image input",
    modes: ["tokens"],
    requiresImageMember: true,
  },
  {
    key: "output_price_per_million",
    zh: "输出",
    en: "Output",
    modes: ["tokens"],
  },
  {
    key: "cache_read_price_per_million",
    zh: "缓存读取",
    en: "Cache read",
    modes: ["tokens"],
  },
  {
    key: "cache_write_price_per_million",
    zh: "缓存写入",
    en: "Cache write",
    modes: ["tokens"],
  },
  {
    key: "image_price_per_image",
    zh: "每张价格",
    en: "Per image",
    modes: ["non_tokens"],
  },
] as const;

function isImageMember(group: ModelPrice) {
  return group.protocols.includes("openai_image");
}

function fieldsForMode(mode: BillingMode) {
  return PRICE_FIELDS.filter((field) => field.modes.includes(mode));
}

function isFieldApplicable(
  field: PriceField,
  mode: BillingMode,
  group: ModelPrice,
) {
  return (
    field.modes.includes(mode) &&
    (!field.requiresImageMember || isImageMember(group))
  );
}

function PriceEditor({
  group,
  locale,
  onClose,
  onSaved,
}: {
  group: ModelPrice;
  locale: Locale;
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const isChinese = locale === "zh-CN";
  const [mode, setMode] = useState(group.pricing_mode);
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      PRICE_FIELDS.map(({ key }) => [key, String(group[key])]),
    ),
  );
  const [saving, setSaving] = useState(false);
  const hasImageMember = isImageMember(group);
  const fields = PRICE_FIELDS.filter((field) =>
    isFieldApplicable(field, mode, group),
  );

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const parsed = Object.fromEntries(
      PRICE_FIELDS.map(({ key }) => [
        key,
        mode === "free" ? 0 : Number(values[key]),
      ]),
    );
    if (
      PRICE_FIELDS.some(
        ({ key }) => !Number.isFinite(parsed[key]) || parsed[key] < 0,
      )
    ) {
      toast.error(
        isChinese
          ? "价格必须是大于等于 0 的数字"
          : "Prices must be numbers greater than or equal to 0",
      );
      return;
    }
    setSaving(true);
    try {
      await apiRequest(
        `/admin/model-prices/${encodeURIComponent(group.model_key)}`,
        {
          method: "PUT",
          body: JSON.stringify({
            display_name: group.model_key,
            ...parsed,
            pricing_mode: mode,
          }),
        },
      );
      await onSaved();
      onClose();
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          isChinese ? "保存价格失败" : "Failed to save price",
        ),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent className="flex max-h-[min(86dvh,760px)] flex-col gap-0 overflow-hidden p-0 sm:max-w-[560px]">
        <DialogHeader className="shrink-0 space-y-control gap-0 px-4 py-4 pr-12">
          <DialogTitle>{isChinese ? "模型价格" : "Model prices"}</DialogTitle>
        </DialogHeader>
        <form className="flex min-h-0 flex-1 flex-col" onSubmit={submit}>
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-2">
            <Field className="gap-1">
              <FieldLabel
                htmlFor="price-model"
                className="text-sm text-muted-foreground"
              >
                {isChinese ? "模型" : "Model"}
              </FieldLabel>
              <Input id="price-model" value={group.model_key} readOnly />
            </Field>
            <Field className="gap-1 sm:w-[calc(50%-10px)]">
              <FieldLabel
                htmlFor="price-mode"
                className="text-sm text-muted-foreground"
              >
                {isChinese ? "计费模式" : "Billing mode"}
              </FieldLabel>
              <Select
                value={mode}
                disabled={saving}
                onValueChange={(value) => {
                  if (
                    value === "free" ||
                    value === "tokens" ||
                    value === "non_tokens"
                  )
                    setMode(value);
                }}
              >
                <SelectTrigger id="price-mode">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem value="free">
                      {isChinese ? "免费" : "Free"}
                    </SelectItem>
                    <SelectItem value="tokens">
                      {isChinese ? "Token 计费" : "Token billing"}
                    </SelectItem>
                    {hasImageMember ? (
                      <SelectItem value="non_tokens">
                        {isChinese ? "按张计费" : "Per-image billing"}
                      </SelectItem>
                    ) : null}
                  </SelectGroup>
                </SelectContent>
              </Select>
            </Field>
            <div
              className={
                mode === "tokens"
                  ? "grid grid-cols-1 gap-5 sm:grid-cols-2"
                  : "grid gap-5"
              }
            >
              {fields.map(({ key, zh, en }) => (
                <Field key={key} className="gap-1">
                  <FieldLabel
                    htmlFor={`price-${key}`}
                    className="text-sm text-muted-foreground"
                  >
                    {isChinese ? zh : en}
                    {mode === "tokens"
                      ? "（USD / 1M tokens）"
                      : isChinese
                        ? "（USD / 张）"
                        : " (USD / image)"}
                  </FieldLabel>
                  <Input
                    id={`price-${key}`}
                    type="number"
                    required
                    min="0"
                    step="any"
                    inputMode="decimal"
                    value={values[key]}
                    disabled={saving}
                    onChange={(event) =>
                      setValues((current) => ({
                        ...current,
                        [key]: event.target.value,
                      }))
                    }
                  />
                </Field>
              ))}
            </div>
            {mode === "tokens" && hasImageMember ? (
              <p className="text-xs leading-5 text-muted-foreground">
                {isChinese
                  ? "图片 Token 按“图片输入”单价计费。"
                  : "Image tokens use the Image input rate."}
              </p>
            ) : null}
            <p className="text-xs leading-5 text-muted-foreground">
              {isChinese
                ? "手动价格不会被同步覆盖；点击解锁可恢复自动价格。"
                : "Manual prices survive sync; unlock to restore automatic pricing."}
            </p>
          </div>
          <DialogFooter className="shrink-0 px-4 pt-3 pb-4">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={saving}
              onClick={onClose}
            >
              {isChinese ? "取消" : "Cancel"}
            </Button>
            <Button type="submit" size="sm" disabled={saving}>
              {isChinese ? "保存" : "Save"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ModelPricesScreen() {
  const { locale } = useI18n();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<ModelPrice | null>(null);
  const [syncing, setSyncing] = useState(false);
  const prices = useQuery({
    queryKey: ["model-prices"],
    queryFn: () => apiRequest<{ items: ModelPrice[] }>("/admin/model-prices"),
  });
  const isChinese = locale === "zh-CN";
  const searchPlaceholder = isChinese
    ? "搜索模型名称..."
    : "Search model name...";
  const rows = (prices.data?.items ?? []).filter((group) =>
    group.model_key.toLowerCase().includes(search.trim().toLowerCase()),
  );
  const {
    pageRows: pagedRows,
    resetPage,
    paginationProps,
  } = useClientPagination(rows);
  const rowsByMode = (mode: BillingMode) =>
    pagedRows.filter((group) => group.pricing_mode === mode);

  async function refresh() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["groups"] }),
      queryClient.invalidateQueries({ queryKey: ["model-prices"] }),
    ]);
  }

  async function syncPrices() {
    if (syncing) return;
    setSyncing(true);
    try {
      await apiRequest("/admin/model-price-sync-jobs", { method: "POST" });
      await refresh();
      toast.success(isChinese ? "模型价格已同步" : "Model prices synced");
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          isChinese ? "同步价格失败" : "Failed to sync prices",
        ),
      );
    } finally {
      setSyncing(false);
    }
  }

  const [priceTab, setPriceTab] = useState<
    "all" | "tokens" | "non_tokens" | "free"
  >("all");
  const visibleModes =
    priceTab === "all"
      ? (["tokens", "non_tokens", "free"] as const)
      : ([priceTab] as const);

  return (
    <section className="space-y-4 pb-10">
      <PageHeader
        title={isChinese ? "价格" : "Pricing"}
        actions={
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="text-muted-foreground hover:text-foreground"
            disabled={prices.isFetching || syncing}
            onClick={() => void syncPrices()}
            aria-label={isChinese ? "同步价格" : "Sync prices"}
          >
            <RefreshCw
              className={
                prices.isFetching || syncing ? "animate-spin" : undefined
              }
            />
            {isChinese ? "同步价格" : "Sync prices"}
          </Button>
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <FilterPillGroup
          value={priceTab}
          ariaLabel={isChinese ? "计费模式筛选" : "Billing mode filter"}
          onValueChange={setPriceTab}
          options={[
            { value: "all", label: isChinese ? "全部" : "All" },
            { value: "tokens", label: isChinese ? "按 Token" : "Token" },
            { value: "non_tokens", label: isChinese ? "按张" : "Per image" },
            { value: "free", label: isChinese ? "免费" : "Free" },
          ]}
        />
        <ToolbarSearchInput
          value={search}
          onChange={(value) => {
            setSearch(value);
            resetPage();
          }}
          onClear={() => {
            setSearch("");
            resetPage();
          }}
          placeholder={searchPlaceholder}
          clearLabel={isChinese ? "清除搜索" : "Clear search"}
          className="w-full sm:w-64"
        />
      </div>
      {visibleModes.map((mode) => {
        const modeRows = rowsByMode(mode);
        if (!modeRows.length) return null;
        const fields = fieldsForMode(mode);
        return (
          <div key={mode} className="space-y-control">
            <h2 className="px-1 text-xs font-medium text-muted-foreground">
              {mode === "free"
                ? isChinese
                  ? "免费"
                  : "Free"
                : mode === "tokens"
                  ? isChinese
                    ? "按 Token 计费"
                    : "Token billing"
                  : isChinese
                    ? "按张计费"
                    : "Per-image billing"}
            </h2>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{isChinese ? "模型" : "Model"}</TableHead>
                  {fields.map(({ key, zh, en }) => (
                    <TableHead key={key} className="text-right">
                      <div>{isChinese ? zh : en}</div>
                      <div className="font-normal">
                        {key === "image_price_per_image"
                          ? isChinese
                            ? "USD / 张"
                            : "USD / image"
                          : "USD / 1M tokens"}
                      </div>
                    </TableHead>
                  ))}
                  <TableHead className="w-[84px]" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {modeRows.map((group) => {
                  const Avatar = getModelGroupAvatar(group.model_key);
                  return (
                    <TableRow key={group.model_key}>
                      <TableCell className="py-control">
                        <div className="flex h-7 max-w-[9.5rem] min-w-0 items-center gap-2 overflow-hidden sm:max-w-[14rem] lg:max-w-[15.5rem] 2xl:max-w-[22rem]">
                          <Avatar size={16} />
                          <TruncatedTooltip
                            content={group.model_key}
                            side="top"
                            contentClassName="max-w-sm break-all font-mono"
                          >
                            <span className="min-w-0 truncate text-sm font-medium">
                              {group.model_key}
                            </span>
                          </TruncatedTooltip>
                          {group.manual_override ? (
                            <LockKeyhole className="size-3.5 shrink-0 text-muted-foreground" />
                          ) : null}
                        </div>
                      </TableCell>
                      {fields.map((field) => (
                        <TableCell
                          key={field.key}
                          className="py-control text-right tabular-nums"
                        >
                          {!isFieldApplicable(field, mode, group) ? (
                            <span className="text-muted-foreground">—</span>
                          ) : (
                            formatMoney(group[field.key])
                          )}
                        </TableCell>
                      ))}
                      <TableCell className="py-control text-right">
                        <div className="flex items-center justify-end gap-relationship">
                          {group.manual_override ? (
                            <Button
                              type="button"
                              size="icon-sm"
                              variant="ghost"
                              className="h-7 w-7 text-muted-foreground shadow-none"
                              aria-label={`${isChinese ? "恢复自动同步" : "Restore automatic sync"} ${group.model_key}`}
                              onClick={async () => {
                                try {
                                  await apiRequest(
                                    `/admin/model-prices/${encodeURIComponent(group.model_key)}/restore-automatic`,
                                    { method: "POST" },
                                  );
                                  await refresh();
                                  toast.success(
                                    isChinese
                                      ? "已恢复自动同步"
                                      : "Automatic sync restored",
                                  );
                                } catch (error) {
                                  toast.error(
                                    getApiErrorMessage(
                                      error,
                                      isChinese
                                        ? "恢复自动同步失败"
                                        : "Failed to restore automatic sync",
                                    ),
                                  );
                                }
                              }}
                            >
                              <Unlock className="size-3.5 stroke-1" />
                            </Button>
                          ) : null}
                          <Button
                            type="button"
                            size="icon-sm"
                            variant="ghost"
                            className="h-7 w-7 text-muted-foreground shadow-none"
                            aria-label={`${isChinese ? "编辑" : "Edit"} ${group.model_key}`}
                            onClick={() => setEditing(group)}
                          >
                            <Pencil className="size-3.5 stroke-1" />
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        );
      })}
      {prices.isError && (
        <Alert variant="destructive">
          <AlertDescription>
            {getApiErrorMessage(
              prices.error,
              isChinese ? "价格加载失败" : "Failed to load prices",
            )}
          </AlertDescription>
        </Alert>
      )}
      {!prices.isLoading && !prices.isError && rows.length === 0 ? (
        <Table>
          <TableBody>
            <TableRow>
              <TableCell
                colSpan={2}
                className="h-32 text-center text-muted-foreground"
              >
                {isChinese ? "暂无价格" : "No prices"}
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      ) : null}
      <TablePagination locale={locale} {...paginationProps} />
      {editing ? (
        <PriceEditor
          group={editing}
          locale={locale}
          onClose={() => setEditing(null)}
          onSaved={refresh}
        />
      ) : null}
    </section>
  );
}
