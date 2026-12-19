import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { cn } from "@/lib/classNames";

const spacingTheme = readFileSync(
  new URL("../globals.css", import.meta.url),
  "utf8",
);
const sourceRoot = fileURLToPath(new URL("../", import.meta.url));

function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    return /\.(tsx?|css)$/.test(entry.name) ? [path] : [];
  });
}

describe("cn semantic spacing tokens", () => {
  it("keeps the last spacing token when utilities conflict", () => {
    expect(cn("gap-2", "gap-control")).toBe("gap-control");
    expect(cn("gap-control", "gap-section")).toBe("gap-section");
    expect(cn("p-section", "p-panel")).toBe("p-panel");
  });

  it("preserves compatible directional spacing utilities", () => {
    expect(cn("p-section", "px-control")).toBe("p-section px-control");
  });

  it("defines each semantic token on the four-pixel scale", () => {
    for (const [name, pixels] of [
      ["relationship", 4],
      ["control", 8],
      ["field", 12],
      ["section", 16],
      ["panel", 20],
      ["region", 24],
      ["page", 32],
    ]) {
      const token = spacingTheme.match(
        new RegExp(`--spacing-${name}:\\s*([\\d.]+)rem`),
      );

      expect(token).not.toBeNull();
      expect(Number(token?.[1]) * 16).toBe(pixels);
    }
  });

  it("keeps page spacing on the shared scale", () => {
    const unscaledSpacing = sourceFiles(sourceRoot).flatMap((path) => {
      const source = readFileSync(path, "utf8");
      const spacingClasses = source.match(
        /(?<![\w-])-?(?:gap(?:-[xy])?|space-[xy]|p(?:[xytrbl])?|m(?:[xytrbl])?|top|right|bottom|left|inset(?:-[xy])?)-\d+\.\d+(?![\w./])/g,
      );

      return (spacingClasses ?? []).map(
        (spacingClass) => `${relative(sourceRoot, path)} ${spacingClass}`,
      );
    });

    expect(unscaledSpacing).toEqual([]);
  });
});
