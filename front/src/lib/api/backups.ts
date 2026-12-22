import { apiFetch, apiRequest } from "./client";
export type ConfigImportResult = { rows_affected: Record<string, number> };

export async function downloadConfigBackup(options?: {
  shouldIncludeLogs?: boolean;
  shouldIncludeGatewayApiKeys?: boolean;
}) {
  const suggestedName = `lens-backup-${new Date().toISOString().replace(/\D/g, "").slice(0, 14)}.json`;
  const browser = window as Window & {
    showSaveFilePicker?: (options: {
      suggestedName: string;
    }) => Promise<FileSystemFileHandle>;
  };
  let fileHandle: FileSystemFileHandle | undefined;
  if (options?.shouldIncludeLogs && browser.showSaveFilePicker) {
    try {
      fileHandle = await browser.showSaveFilePicker({ suggestedName });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError")
        return null;
      if (!(error instanceof DOMException && error.name === "SecurityError"))
        throw error;
    }
  }

  const params = new URLSearchParams();
  params.set("include_logs", String(Boolean(options?.shouldIncludeLogs)));
  params.set(
    "include_gateway_api_keys",
    String(Boolean(options?.shouldIncludeGatewayApiKeys)),
  );
  const response = await apiFetch(
    `/admin/backups/export?${params.toString()}`,
    { method: "GET" },
  );
  const match = response.headers
    .get("content-disposition")
    ?.match(/filename="([^"]+)"/i);
  const filename = match?.[1] ?? suggestedName;
  if (fileHandle) {
    const writable = await fileHandle.createWritable();
    if (response.body) await response.body.pipeTo(writable);
    else await writable.close();
    return { filename: fileHandle.name };
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
  return { filename };
}

export function importConfigBackup(file: File) {
  const formData = new FormData();
  formData.append("file", file);
  return apiRequest<ConfigImportResult>("/admin/backups/import", {
    method: "POST",
    body: formData,
  });
}
