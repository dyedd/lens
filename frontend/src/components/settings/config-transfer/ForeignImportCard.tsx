import { CircleAlert, FileInput, FileUp, RotateCcw } from "lucide-react";
import { type DragEvent, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { SettingsSection } from "@/components/ui/SettingsLayout";
import { Spinner } from "@/components/ui/Spinner";
import { useForeignImport } from "@/hooks/useForeignImport";
import type { ForeignSiteFormat } from "@/lib/api/foreignImports";
import type { SiteBatchImportResult } from "@/lib/api/sites";
import { formatErrorSummary } from "@/lib/errorFormatting";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

const FORMAT_LABELS: Record<ForeignSiteFormat, [string, string]> = {
  lens: ["Lens 备份", "Lens backup"],
  metapi: ["Metapi", "Metapi"],
  sub2api: ["Sub2API", "Sub2API"],
  ccload: ["ccLoad", "ccLoad"],
  all_api_hub: ["All API Hub", "All API Hub"],
  octopus: ["Octopus", "Octopus"],
  cli_proxy_api: ["CLIProxyAPI", "CLIProxyAPI"],
};

const SKIP_REASON_LABELS: Record<string, [string, string]> = {
  duplicate_name: ["名称已存在", "Name already exists"],
  duplicate_in_file: ["文件内重名", "Duplicate in file"],
  batch_validation_failed: ["批次校验未通过", "Batch validation failed"],
};

function formatLabel(locale: Locale, format: ForeignSiteFormat) {
  const [zh, en] = FORMAT_LABELS[format];
  return titleForLocale(locale, zh, en);
}

export function ForeignImportCard({ locale }: { locale: Locale }) {
  const {
    file,
    preview,
    selectedIndexes,
    isPreviewing,
    isImporting,
    importResult,
    loadFile,
    toggleSite,
    toggleAllSites,
    importSelected,
  } = useForeignImport(locale);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const isReady = preview !== null;
  const selectedCount = selectedIndexes.size;

  function handleDrop(event: DragEvent<HTMLButtonElement>) {
    event.preventDefault();
    setIsDragging(false);
    const droppedFile = event.dataTransfer.files?.[0];
    if (droppedFile) {
      void loadFile(droppedFile);
    }
  }

  function importOutcomeReason(item: SiteBatchImportResult["items"][number]) {
    const reasonLabels = SKIP_REASON_LABELS[item.reason];
    const raw = reasonLabels
      ? titleForLocale(locale, reasonLabels[0], reasonLabels[1])
      : item.reason;
    return formatErrorSummary(raw) ?? raw;
  }

  return (
    <SettingsSection
      title={titleForLocale(
        locale,
        "导入其他平台的渠道",
        "Import channels from another platform",
      )}
      actions={
        isReady && file ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 gap-control px-control text-sm text-muted-foreground shadow-none"
            disabled={isImporting}
            onClick={() => fileInputRef.current?.click()}
          >
            <RotateCcw className="size-3.5" />
            {titleForLocale(locale, "换一个文件", "Change file")}
          </Button>
        ) : null
      }
    >
      <div className="space-y-field">
        <input
          ref={fileInputRef}
          type="file"
          accept=".json,.yaml,.yml,.csv,application/json,application/yaml,text/csv"
          className="hidden"
          onChange={(event) => {
            void loadFile(event.target.files?.[0] ?? null);
            event.target.value = "";
          }}
        />

        {!isReady ? (
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={isPreviewing}
            onDragOver={(event) => {
              event.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={handleDrop}
            className={`flex w-full flex-col items-center gap-control rounded-md bg-muted/35 px-section py-10 text-center outline-none transition-colors hover:bg-muted/50 focus-visible:ring-1 focus-visible:ring-primary/40 disabled:cursor-wait ${
              isDragging ? "bg-muted/50 ring-1 ring-primary" : ""
            }`}
          >
            {isPreviewing ? (
              <Spinner className="size-5" />
            ) : (
              <FileUp className="size-5 text-muted-foreground" />
            )}
            <span className="text-sm font-medium">
              {isPreviewing
                ? titleForLocale(
                    locale,
                    "正在识别文件...",
                    "Recognizing file...",
                  )
                : titleForLocale(
                    locale,
                    "选择备份文件，或拖拽到此处",
                    "Choose a backup file, or drop it here",
                  )}
            </span>
          </button>
        ) : (
          <>
            <div className="flex min-w-0 flex-wrap items-center gap-control">
              <Badge variant="secondary" className="shrink-0">
                {formatLabel(locale, preview.format)}
              </Badge>
              <span className="min-w-0 max-w-full truncate text-sm text-foreground">
                {file?.name}
              </span>
              <span className="text-xs text-muted-foreground">
                {file
                  ? titleForLocale(
                      locale,
                      `${Math.max(file.size / 1024, 0.1).toFixed(1)} KB`,
                      `${Math.max(file.size / 1024, 0.1).toFixed(1)} KB`,
                    )
                  : ""}
              </span>
            </div>

            {preview.warnings.length > 0 ? (
              <div className="flex flex-col gap-relationship">
                {preview.warnings.map((warning) => (
                  <p
                    key={warning}
                    className="flex items-start gap-control text-xs text-muted-foreground"
                  >
                    <CircleAlert className="mt-relationship size-3.5 shrink-0" />
                    {warning}
                  </p>
                ))}
              </div>
            ) : null}

            {preview.sites.length > 0 ? (
              <div className="flex flex-col">
                <div className="flex items-center justify-between pb-relationship">
                  <span className="text-xs text-muted-foreground">
                    {titleForLocale(
                      locale,
                      `识别到 ${preview.sites.length} 个渠道`,
                      `Recognized ${preview.sites.length} channels`,
                    )}
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="default"
                    className="px-control text-sm"
                    onClick={toggleAllSites}
                  >
                    {selectedCount === preview.sites.length
                      ? titleForLocale(locale, "全不选", "Deselect all")
                      : titleForLocale(locale, "全选", "Select all")}
                  </Button>
                </div>
                <div className="max-h-80 divide-y overflow-y-auto pr-relationship">
                  {preview.sites.map((site, index) => {
                    const checkboxId = `foreign-site-${index}`;
                    return (
                      <label
                        key={checkboxId}
                        htmlFor={checkboxId}
                        className="flex min-w-0 cursor-pointer items-center gap-field py-field"
                      >
                        <Checkbox
                          id={checkboxId}
                          checked={selectedIndexes.has(index)}
                          onCheckedChange={() => toggleSite(index)}
                        />
                        <span className="flex min-w-0 flex-1 flex-col">
                          <span className="truncate text-sm font-medium text-foreground">
                            {site.name}
                            {!site.enabled && (
                              <span className="ml-control text-xs font-normal text-muted-foreground">
                                {titleForLocale(locale, "已停用", "Disabled")}
                              </span>
                            )}
                          </span>
                          <span className="truncate text-xs text-muted-foreground">
                            {site.base_urls[0] ?? ""}
                            {site.tags.length > 0
                              ? ` · ${site.tags.join(" / ")}`
                              : ""}
                          </span>
                        </span>
                        <span className="shrink-0 whitespace-nowrap text-right text-xs tabular-nums text-muted-foreground">
                          {titleForLocale(
                            locale,
                            `${site.credential_count} 个密钥 · ${site.model_count} 个模型`,
                            `${site.credential_count} keys · ${site.model_count} models`,
                          )}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            ) : null}

            {importResult ? (
              <div className="flex flex-col gap-control rounded-md bg-muted/35 px-section py-field">
                <p className="text-sm font-medium text-foreground">
                  {titleForLocale(
                    locale,
                    `已创建 ${importResult.created_count} 个渠道`,
                    `Created ${importResult.created_count} channels`,
                  )}
                  {importResult.skipped_count > 0
                    ? titleForLocale(
                        locale,
                        `，跳过 ${importResult.skipped_count} 个`,
                        `, skipped ${importResult.skipped_count}`,
                      )
                    : null}
                </p>
                {importResult.items
                  .filter((item) => item.status !== "created")
                  .map((item) => {
                    const fallbackReason = importOutcomeReason(item);
                    return (
                      <div
                        key={item.index}
                        className="flex flex-wrap items-baseline gap-x-control gap-y-relationship text-xs"
                      >
                        <Badge
                          variant={
                            item.status === "error"
                              ? "destructive"
                              : "secondary"
                          }
                          className="shrink-0 font-normal"
                        >
                          {item.status === "error"
                            ? titleForLocale(locale, "错误", "Error")
                            : item.status === "skipped"
                              ? titleForLocale(locale, "已跳过", "Skipped")
                              : titleForLocale(
                                  locale,
                                  "未提交",
                                  "Not committed",
                                )}
                        </Badge>
                        <span className="min-w-0 break-words font-medium text-foreground">
                          {item.name}
                        </span>
                        {item.errors.length ? (
                          <ul className="min-w-0 space-y-relationship text-muted-foreground">
                            {item.errors.map((error, index) => {
                              const summary =
                                formatErrorSummary(error.message) ??
                                error.message;
                              return (
                                <li
                                  key={`${error.field}-${index}`}
                                  className="flex flex-wrap items-baseline gap-relationship break-words"
                                >
                                  {error.field ? (
                                    <span className="font-mono text-foreground/80">
                                      {error.field}:
                                    </span>
                                  ) : null}
                                  <span>{summary}</span>
                                </li>
                              );
                            })}
                          </ul>
                        ) : (
                          <span className="min-w-0 break-words text-muted-foreground">
                            {fallbackReason || "-"}
                          </span>
                        )}
                      </div>
                    );
                  })}
              </div>
            ) : null}

            <div className="flex flex-wrap items-center justify-between gap-field">
              <span className="text-sm text-muted-foreground">
                {titleForLocale(
                  locale,
                  `已选 ${selectedCount} / ${preview.sites.length} 个渠道`,
                  `${selectedCount} of ${preview.sites.length} channels selected`,
                )}
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 gap-control px-control text-sm text-muted-foreground shadow-none"
                disabled={
                  selectedCount === 0 ||
                  isImporting ||
                  !preview.payload ||
                  preview.format === "lens"
                }
                onClick={() => void importSelected()}
              >
                {isImporting ? (
                  <Spinner className="size-3.5" />
                ) : (
                  <FileInput className="size-3.5" />
                )}
                {isImporting
                  ? titleForLocale(locale, "导入中...", "Importing...")
                  : titleForLocale(
                      locale,
                      "导入所选渠道",
                      "Import selected channels",
                    )}
              </Button>
            </div>
          </>
        )}
      </div>
    </SettingsSection>
  );
}
