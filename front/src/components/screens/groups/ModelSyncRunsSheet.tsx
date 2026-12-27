import { useQuery } from "@tanstack/react-query";
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/Accordion";
import { Alert, AlertDescription } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/Sheet";
import { Spinner } from "@/components/ui/Spinner";
import { useAppTimeZone } from "@/hooks/useAppTimeZone";
import { apiRequest, getApiErrorMessage } from "@/lib/api/client";
import type { ModelGroupMemberChange } from "@/lib/api/groups";
import type { ChannelModelSyncResponse } from "@/lib/api/sites";
import { formatLogDateTime } from "@/lib/datetime";

type Locale = "zh-CN" | "en-US";

interface ModelSyncRunsSheetProps {
  open: boolean;
  locale: Locale;
  onOpenChange: (open: boolean) => void;
}

type RunSection = { key: string; title: string; lines: string[] };

function formatChange(change: ModelGroupMemberChange, locale: Locale) {
  const where = [change.channel_name, change.credential_name]
    .filter(Boolean)
    .join(" · ");
  return locale === "zh-CN"
    ? `${change.model_name} → ${change.group_name}${where ? `（${where}）` : ""}`
    : `${change.model_name} → ${change.group_name}${where ? ` (${where})` : ""}`;
}

function buildRunSections(
  run: ChannelModelSyncResponse,
  locale: Locale,
): RunSection[] {
  const isZh = locale === "zh-CN";
  const sections: RunSection[] = [
    {
      key: "failed",
      title: isZh ? "拉取失败" : "Fetch failed",
      lines: run.items
        .filter((item) => item.status === "failed")
        .map(
          (item) =>
            `${item.site_name} · ${item.credential_name || item.credential_id}：${item.error}`,
        ),
    },
    {
      key: "created",
      title: isZh ? "新建模型组" : "Groups created",
      lines: run.groups.created_groups.map((group) => group.name),
    },
    {
      key: "joined",
      title: isZh ? "加入模型组" : "Joined groups",
      lines: run.groups.added.map((change) => formatChange(change, locale)),
    },
    {
      key: "pending",
      title: isZh ? "等你确认" : "Needs your call",
      lines: run.groups.pending.map((model) =>
        model.similar_group_names.length
          ? isZh
            ? `${model.model_name}：建议加入 ${model.similar_group_names.join("、")}`
            : `${model.model_name}: suggested group ${model.similar_group_names.join(", ")}`
          : model.similar_model_names.length
            ? isZh
              ? `${model.model_name}：和 ${model.similar_model_names.join("、")} 名字相近`
              : `${model.model_name}: close to ${model.similar_model_names.join(", ")}`
            : model.model_name,
      ),
    },
    {
      key: "removed",
      title: isZh ? "已移除的成员" : "Removed members",
      lines: run.groups.removed.map((change) => formatChange(change, locale)),
    },
    {
      key: "missing",
      title: isZh ? "已移除的模型" : "Removed models",
      lines: run.items
        .filter((item) => item.missing.length)
        .map(
          (item) =>
            `${item.site_name} · ${item.credential_name || item.credential_id}：${item.missing.join("、")}`,
        ),
    },
  ];
  return sections.filter((section) => section.lines.length);
}

function formatRunSummary(run: ChannelModelSyncResponse, locale: Locale) {
  const isZh = locale === "zh-CN";
  const removedModels = new Set(run.items.flatMap((item) => item.missing)).size;
  const joinedMembers = run.groups.added.length;
  const removedMembers = run.groups.removed.length;
  const failed = run.items.filter((item) => item.status === "failed").length;
  const parts = [
    run.groups.created_groups.length &&
      (isZh
        ? `建组 ${run.groups.created_groups.length}`
        : `${run.groups.created_groups.length} groups`),
    !run.groups.created_groups.length &&
      joinedMembers &&
      (isZh ? `加入 ${joinedMembers}` : `${joinedMembers} joined`),
    run.groups.pending.length &&
      (isZh
        ? `待确认 ${run.groups.pending.length}`
        : `${run.groups.pending.length} pending`),
    removedModels &&
      (isZh ? `移除 ${removedModels}` : `${removedModels} removed`),
    !removedModels &&
      removedMembers &&
      (isZh ? `移出 ${removedMembers}` : `${removedMembers} removed`),
    failed && (isZh ? `失败 ${failed}` : `${failed} failed`),
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : isZh ? "无变化" : "No changes";
}

export function ModelSyncRunsSheet({
  open,
  locale,
  onOpenChange,
}: ModelSyncRunsSheetProps) {
  const isZh = locale === "zh-CN";
  const timeZone = useAppTimeZone();
  const runsQuery = useQuery({
    queryKey: ["groups", "model-sync-runs"],
    queryFn: () =>
      apiRequest<ChannelModelSyncResponse[]>("/admin/model-sync-runs?limit=30"),
    enabled: open,
  });
  const runs = runsQuery.data ?? [];

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        aria-describedby={undefined}
        className="flex flex-col gap-0 sm:max-w-[480px]"
      >
        <SheetHeader>
          <SheetTitle>{isZh ? "同步记录" : "Sync history"}</SheetTitle>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto px-region py-panel">
          {runsQuery.isLoading ? (
            <div className="flex justify-center py-10">
              <Spinner />
            </div>
          ) : runsQuery.isError ? (
            <Alert variant="destructive">
              <AlertDescription>
                {getApiErrorMessage(
                  runsQuery.error,
                  isZh ? "同步记录加载失败" : "Failed to load sync history",
                )}
              </AlertDescription>
            </Alert>
          ) : !runs.length ? (
            <p className="rounded-xl bg-muted/45 px-field py-region text-center text-xs text-muted-foreground">
              {isZh
                ? "手动同步或定时同步后会记录。"
                : "Recorded after manual or scheduled syncs."}
            </p>
          ) : (
            <Accordion type="multiple" className="divide-y divide-border/50">
              {runs.map((run) => {
                const sections = buildRunSections(run, locale);
                return (
                  <AccordionItem key={run.id} value={run.id}>
                    <AccordionTrigger className="items-center py-field text-[13px] hover:no-underline">
                      <span className="flex min-w-0 flex-1 items-center justify-between gap-field pr-control">
                        <span className="font-medium tabular-nums">
                          {run.started_at
                            ? formatLogDateTime(
                                run.started_at,
                                locale,
                                timeZone,
                              )
                            : ""}
                        </span>
                        <span className="truncate font-normal text-muted-foreground">
                          {formatRunSummary(run, locale)}
                        </span>
                      </span>
                    </AccordionTrigger>
                    <AccordionContent className="flex flex-col gap-field">
                      {sections.length ? (
                        sections.map((section) => (
                          <div
                            key={section.key}
                            className="flex flex-col gap-relationship"
                          >
                            <div className="flex items-center gap-control">
                              <span className="text-xs font-medium">
                                {section.title}
                              </span>
                              <Badge variant="secondary">
                                {section.lines.length}
                              </Badge>
                            </div>
                            <ul className="flex flex-col gap-relationship rounded-md bg-muted/35 px-field py-control">
                              {section.lines.map((line, index) => (
                                <li
                                  key={`${section.key}-${index}`}
                                  className="break-all font-mono text-xs text-muted-foreground"
                                >
                                  {line}
                                </li>
                              ))}
                            </ul>
                          </div>
                        ))
                      ) : (
                        <p className="text-xs text-muted-foreground">
                          {isZh
                            ? "这次同步没有带来变化。"
                            : "This sync changed nothing."}
                        </p>
                      )}
                    </AccordionContent>
                  </AccordionItem>
                );
              })}
            </Accordion>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
