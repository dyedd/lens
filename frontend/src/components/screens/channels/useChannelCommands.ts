import type { QueryClient } from "@tanstack/react-query";
import { type ChangeEvent, useRef, useState } from "react";
import { toast } from "sonner";
import { apiFetch, apiRequest, getApiErrorMessage } from "@/lib/api/client";
import {
  importSites,
  type Site,
  type SiteBatchImportResult,
  syncChannelModels,
} from "@/lib/api/sites";
import {
  batchImportTemplateText,
  parseBatchImportPayload,
} from "./channelBatchImport";
import type { Locale } from "./channelTypes";

type ChannelFormController = {
  editingSiteId: string | null;
  setEditingSiteId: (value: string | null) => void;
  setIsDialogOpen: (value: boolean) => void;
};

export function useChannelPersistence({
  locale,
  queryClient,
  invalidateChannelData,
  editor,
}: {
  locale: Locale;
  queryClient: QueryClient;
  invalidateChannelData: () => Promise<void>;
  editor: ChannelFormController;
}) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Site | null>(null);

  async function removeSite(site: Site) {
    setBusyId(site.id);
    try {
      await apiFetch(`/admin/sites/${site.id}`, { method: "DELETE" });
      queryClient.setQueryData<Site[]>(["sites"], (current) =>
        (current ?? []).filter((item) => item.id !== site.id),
      );
      setDeleteTarget(null);
      if (editor.editingSiteId === site.id) {
        editor.setIsDialogOpen(false);
        editor.setEditingSiteId(null);
      }
      toast.success(locale === "zh-CN" ? "渠道已删除" : "Channel deleted");
      await invalidateChannelData();
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === "zh-CN" ? "删除渠道失败" : "Failed to delete channel",
        ),
      );
    } finally {
      setBusyId(null);
    }
  }

  async function toggleSiteEnabled(site: Site, enabled: boolean) {
    setBusyId(site.id);
    try {
      const updatedSite = await apiRequest<Site>(
        `/admin/sites/${site.id}/enabled`,
        {
          method: "PUT",
          body: JSON.stringify({ enabled }),
        },
      );
      queryClient.setQueryData<Site[]>(["sites"], (current) =>
        (current ?? []).map((item) =>
          item.id === updatedSite.id ? updatedSite : item,
        ),
      );
      toast.success(
        enabled
          ? locale === "zh-CN"
            ? "渠道已启用"
            : "Channel enabled"
          : locale === "zh-CN"
            ? "渠道已停用"
            : "Channel disabled",
      );
      await invalidateChannelData();
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === "zh-CN"
            ? "更新渠道状态失败"
            : "Failed to update channel status",
        ),
      );
    } finally {
      setBusyId(null);
    }
  }

  async function applyEnabled(sites: Site[], enabled: boolean) {
    const targets = sites.filter((site) => site.enabled !== enabled);
    if (!targets.length) return;
    setBusyId("bulk");
    try {
      for (const site of targets) {
        const updatedSite = await apiRequest<Site>(
          `/admin/sites/${site.id}/enabled`,
          {
            method: "PUT",
            body: JSON.stringify({ enabled }),
          },
        );
        queryClient.setQueryData<Site[]>(["sites"], (current) =>
          (current ?? []).map((item) =>
            item.id === updatedSite.id ? updatedSite : item,
          ),
        );
      }
      toast.success(
        enabled
          ? locale === "zh-CN"
            ? `已启用 ${targets.length} 个渠道`
            : `Enabled ${targets.length} channels`
          : locale === "zh-CN"
            ? `已停用 ${targets.length} 个渠道`
            : `Disabled ${targets.length} channels`,
      );
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === "zh-CN"
            ? "批量更新渠道状态失败"
            : "Failed to update channel status",
        ),
      );
    } finally {
      await invalidateChannelData();
      setBusyId(null);
    }
  }

  async function removeSites(sites: Site[]) {
    if (!sites.length) return;
    setBusyId("bulk");
    const removedIds = new Set<string>();
    try {
      for (const site of sites) {
        await apiFetch(`/admin/sites/${site.id}`, { method: "DELETE" });
        removedIds.add(site.id);
      }
      setDeleteTarget(null);
      toast.success(
        locale === "zh-CN"
          ? `已删除 ${sites.length} 个渠道`
          : `Deleted ${sites.length} channels`,
      );
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === "zh-CN" ? "批量删除渠道失败" : "Failed to delete channels",
        ),
      );
    } finally {
      queryClient.setQueryData<Site[]>(["sites"], (current) =>
        (current ?? []).filter((item) => !removedIds.has(item.id)),
      );
      await invalidateChannelData();
      setBusyId(null);
    }
  }

  async function syncSites(targetSites?: Site[], marker?: string) {
    const eligibleSites = targetSites?.filter(
      (site) => site.enabled && site.supports_model_listing,
    );
    if (targetSites && !eligibleSites?.length) {
      toast.info(
        locale === "zh-CN"
          ? "没有可同步的启用渠道"
          : "No eligible enabled channels to sync",
      );
      return;
    }
    setBusyId(marker ?? "sync");
    try {
      const result = await syncChannelModels(
        eligibleSites ? { site_ids: eligibleSites.map((site) => site.id) } : {},
      );
      await invalidateChannelData();
      const removedCount = new Set(result.items.flatMap((item) => item.missing))
        .size;
      const failedItems = result.items.filter(
        (item) => item.status === "failed",
      );
      const hasGroupChanges =
        result.groups.added.length > 0 ||
        result.groups.removed.length > 0 ||
        result.groups.created_groups.length > 0;
      if (result.items.length === 0) {
        toast.info(
          locale === "zh-CN"
            ? "没有可同步的启用渠道"
            : "No enabled channels to sync",
        );
      } else if (failedItems.length === result.items.length) {
        toast.error(
          locale === "zh-CN" ? "同步模型失败" : "Failed to sync models",
          { description: failedItems[0]?.error || undefined },
        );
      } else if (failedItems.length > 0) {
        toast.warning(
          locale === "zh-CN"
            ? removedCount > 0
              ? `已移除 ${removedCount} 个模型，另有 ${failedItems.length} 个目标失败`
              : `${failedItems.length} 个目标同步失败`
            : removedCount > 0
              ? `Removed ${removedCount} models; ${failedItems.length} targets failed`
              : `${failedItems.length} targets failed to sync`,
          { description: failedItems[0]?.error || undefined },
        );
      } else if (removedCount > 0) {
        toast.success(
          locale === "zh-CN"
            ? `已同步，移除 ${removedCount} 个上游不存在的模型`
            : `Synced; removed ${removedCount} missing models`,
        );
      } else if (hasGroupChanges) {
        toast.success(
          locale === "zh-CN"
            ? "同步完成，模型组已更新"
            : "Synced; model groups updated",
        );
      } else {
        toast.success(
          locale === "zh-CN" ? "同步完成，无变化" : "Synced; no changes",
        );
      }
    } catch (error) {
      toast.error(
        getApiErrorMessage(
          error,
          locale === "zh-CN" ? "同步模型失败" : "Failed to sync models",
        ),
      );
    } finally {
      setBusyId(null);
    }
  }

  return {
    busyId,
    deleteTarget,
    setDeleteTarget,
    removeSite,
    removeSites,
    syncSites,
    toggleSiteEnabled,
    applyEnabled,
  };
}

export function useChannelTransfer({
  locale,
  invalidateChannelData,
}: {
  locale: Locale;
  invalidateChannelData: () => Promise<void>;
}) {
  const [batchImportOpen, setBatchImportOpen] = useState(false);
  const [batchImportText, setBatchImportText] = useState("");
  const [batchImportError, setBatchImportError] = useState("");
  const [batchImportResult, setBatchImportResult] =
    useState<SiteBatchImportResult | null>(null);
  const [batchImporting, setBatchImporting] = useState(false);
  const importFileRequestId = useRef(0);

  function openBatchImport() {
    importFileRequestId.current += 1;
    setBatchImportText("");
    setBatchImportError("");
    setBatchImportResult(null);
    setBatchImportOpen(true);
  }
  function updateBatchImportText(value: string) {
    importFileRequestId.current += 1;
    setBatchImportText(value);
    setBatchImportError("");
    setBatchImportResult(null);
  }
  async function handleBatchImportFile(event: ChangeEvent<HTMLInputElement>) {
    const requestId = ++importFileRequestId.current;
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      if (requestId !== importFileRequestId.current) return;
      updateBatchImportText(text);
    } catch {
      if (requestId !== importFileRequestId.current) return;
      setBatchImportError(
        locale === "zh-CN" ? "读取文件失败" : "Failed to read file",
      );
      setBatchImportResult(null);
    }
  }
  function downloadBatchImportTemplate() {
    const url = URL.createObjectURL(
      new Blob([batchImportTemplateText()], { type: "application/json" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "lens-channels-import-template.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }
  async function importBatchSites() {
    let payload: ReturnType<typeof parseBatchImportPayload>;
    try {
      payload = parseBatchImportPayload(batchImportText, locale);
    } catch (error) {
      setBatchImportError(
        error instanceof Error
          ? error.message
          : locale === "zh-CN"
            ? "JSON 格式无效"
            : "Invalid JSON format",
      );
      setBatchImportResult(null);
      return;
    }
    setBatchImporting(true);
    setBatchImportError("");
    try {
      const result = await importSites(payload);
      setBatchImportResult(result);
      if (result.error_count) {
        toast.error(
          locale === "zh-CN"
            ? "导入校验失败"
            : "Channel import validation failed",
        );
        return;
      }
      if (result.created_count > 0) {
        await invalidateChannelData();
        toast.success(
          locale === "zh-CN"
            ? `已导入 ${result.created_count} 个渠道`
            : `Imported ${result.created_count} channels`,
        );
        if (!result.skipped_count) setBatchImportOpen(false);
        return;
      }
      toast.info(
        locale === "zh-CN"
          ? "没有新的渠道被导入"
          : "No new channels were imported",
      );
    } catch (error) {
      setBatchImportError(
        getApiErrorMessage(
          error,
          locale === "zh-CN" ? "导入渠道失败" : "Failed to import channels",
        ),
      );
      setBatchImportResult(null);
    } finally {
      setBatchImporting(false);
    }
  }
  return {
    batchImportOpen,
    setBatchImportOpen,
    batchImportText,
    batchImportError,
    batchImportResult,
    batchImporting,
    openBatchImport,
    updateBatchImportText,
    handleBatchImportFile,
    downloadBatchImportTemplate,
    importBatchSites,
  };
}
