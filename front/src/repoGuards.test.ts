import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const FRONTEND_SRC_DIR = path.resolve(import.meta.dirname);

const NATIVE_TITLE_ATTR_RE = /<[a-z][a-z0-9]*\b[^>]*\btitle=/;
const NATIVE_SELECT_RE = /<select\b/;
const ROUNDED_SM_RE = /\brounded-sm\b/;
const HEX_COLOR_RE = /#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/;
const RECHARTS_DEFAULT_STROKE_RE = /\[stroke=['"]#(?:ccc|fff)['"]\]/g;
const DOUBLE_BORDERED_TABLE_RE =
  /rounded-(?:md|lg|xl)[^>]*border[^>]*>\s*<Table\b/;
const PASCAL_TSX_RE = /^[A-Z][A-Za-z0-9]*\.tsx$/;
const HOOK_FILE_RE = /^use[A-Z][A-Za-z0-9]*\.tsx?$/;

function walkSourceFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkSourceFiles(fullPath));
      continue;
    }
    if (
      (entry.name.endsWith(".ts") || entry.name.endsWith(".tsx")) &&
      !entry.name.includes(".test.")
    ) {
      results.push(fullPath);
    }
  }
  return results.sort();
}

function findFrontendGuardViolations(
  relPath: string,
  source: string,
): string[] {
  const violations: string[] = [];
  if (relPath.endsWith(".tsx")) {
    if (NATIVE_TITLE_ATTR_RE.test(source)) {
      violations.push(
        `${relPath}: use Tooltip from '@/components/ui/Tooltip' instead of native HTML title= attribute`,
      );
    }
    if (NATIVE_SELECT_RE.test(source)) {
      violations.push(
        `${relPath}: use '@/components/ui/Select' or TablePagination instead of native <select>`,
      );
    }
    if (ROUNDED_SM_RE.test(source)) {
      violations.push(
        `${relPath}: avoid 'rounded-sm' in UI components; use rounded-md/rounded-lg/rounded-xl`,
      );
    }
    if (HEX_COLOR_RE.test(source.replaceAll(RECHARTS_DEFAULT_STROKE_RE, ""))) {
      violations.push(
        `${relPath}: use CSS design tokens from globals.css instead of hardcoded #hex colors`,
      );
    }
    if (DOUBLE_BORDERED_TABLE_RE.test(source)) {
      violations.push(
        `${relPath}: do not wrap <Table> in another rounded border container`,
      );
    }
  }
  const parts = relPath.split("/");
  const fileName = parts[parts.length - 1] ?? "";
  if (
    parts[0] === "components" &&
    relPath.endsWith(".tsx") &&
    !PASCAL_TSX_RE.test(fileName)
  ) {
    violations.push(
      `${relPath}: component files under src/components/ must use PascalCase.tsx`,
    );
  }
  if (parts[0] === "hooks" && !HOOK_FILE_RE.test(fileName)) {
    violations.push(
      `${relPath}: hook files under src/hooks/ must use useXxx.ts(x) naming`,
    );
  }
  return violations;
}

describe("frontend repository guards", () => {
  it("enforces UI primitives, design tokens, and naming conventions", () => {
    const violations: string[] = [];
    for (const fullPath of walkSourceFiles(FRONTEND_SRC_DIR)) {
      const relPath = path
        .relative(FRONTEND_SRC_DIR, fullPath)
        .replaceAll("\\", "/");
      const source = fs.readFileSync(fullPath, "utf8");
      violations.push(...findFrontendGuardViolations(relPath, source));
    }
    expect(violations).toEqual([]);
  });

  it("rejects violating patterns in synthetic inputs", () => {
    const violations = findFrontendGuardViolations(
      "components/badName.tsx",
      [
        '<div title="hint" className="rounded-sm border-[#2563EB]"><select /></div>',
        '<div className="rounded-xl border"><Table /></div>',
      ].join("\n"),
    );
    expect(violations).toHaveLength(6);
    expect(
      findFrontendGuardViolations("hooks/badHook.ts", "export const x = 1;"),
    ).toHaveLength(1);
  });
});
