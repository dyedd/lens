// @vitest-environment jsdom

import { afterEach, expect, it, vi } from "vitest";
import { downloadConfigBackup } from "./backups";
import { apiFetch } from "./client";

vi.mock("./client", () => ({ apiFetch: vi.fn() }));

afterEach(() => {
  Reflect.deleteProperty(window, "showSaveFilePicker");
  vi.clearAllMocks();
});

it("streams log backups to a selected file", async () => {
  const chunks: Uint8Array[] = [];
  const writable = new WritableStream<Uint8Array>({
    write(chunk) {
      chunks.push(chunk);
    },
  });
  const fileHandle = {
    name: "lens-backup.json",
    createWritable: vi.fn(async () => writable),
  } as unknown as FileSystemFileHandle;
  Object.defineProperty(window, "showSaveFilePicker", {
    configurable: true,
    value: vi.fn(async () => fileHandle),
  });
  vi.mocked(apiFetch).mockResolvedValue(new Response("backup contents"));

  await expect(
    downloadConfigBackup({ shouldIncludeLogs: true }),
  ).resolves.toEqual({ filename: "lens-backup.json" });
  expect(new TextDecoder().decode(Buffer.concat(chunks))).toBe(
    "backup contents",
  );
  expect(fileHandle.createWritable).toHaveBeenCalledOnce();
});

it("does not fetch a backup when the file picker is cancelled", async () => {
  Object.defineProperty(window, "showSaveFilePicker", {
    configurable: true,
    value: vi.fn(async () => {
      throw new DOMException("cancelled", "AbortError");
    }),
  });

  await expect(
    downloadConfigBackup({ shouldIncludeLogs: true }),
  ).resolves.toBeNull();
  expect(apiFetch).not.toHaveBeenCalled();
});
