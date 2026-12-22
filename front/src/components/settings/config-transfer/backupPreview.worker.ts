import { parseBackupPreviewFile } from "./backupPreviewStream";

self.onmessage = async ({ data }: MessageEvent<File>) => {
  try {
    self.postMessage(await parseBackupPreviewFile(data));
  } catch (error) {
    self.postMessage(
      error instanceof Error && error.message === "Invalid backup file"
        ? "invalid"
        : "unreadable",
    );
  }
};
