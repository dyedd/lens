---
id: v4-installation
title: V4 Installation & Setup
priority: HIGH
category: V4 & Migration
---

## Why It Matters

Tailwind CSS v4 ships as a dedicated Vite plugin (`@tailwindcss/vite`), PostCSS plugin (`@tailwindcss/postcss`), CLI (`@tailwindcss/cli`) or, from v4.2, webpack loader (`@tailwindcss/webpack`). The old `tailwindcss` + `postcss` + `autoprefixer` setup no longer applies: imports and vendor prefixing are handled for you. Configuration moves into CSS via `@import "tailwindcss"`; a JS config file is no longer detected automatically (load a legacy one with `@config` only while migrating).

v4 targets Safari 16.4+, Chrome 111+ and Firefox 128+. If you must support older browsers, stay on v3.4.

## Incorrect

```bash
# ❌ v3 install — wrong for v4
npm install -D tailwindcss postcss autoprefixer
npx tailwindcss init -p
```

```js
// ❌ v3 postcss.config.js — not needed in v4 with Vite
module.exports = {
  plugins: {
    tailwindcss: {},
    autoprefixer: {},
  },
}
```

```css
/* ❌ v3 directives — do not use in v4 */
@tailwind base;
@tailwind components;
@tailwind utilities;
```

## Correct

### With Vite (recommended)

```bash
npm install tailwindcss @tailwindcss/vite
```

```ts
// vite.config.ts
import { defineConfig } from 'vite'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [tailwindcss()],
})
```

```css
/* app.css — single import replaces all three @tailwind directives */
@import "tailwindcss";
```

### With PostCSS (Laravel Mix and other PostCSS setups)

```bash
npm install tailwindcss @tailwindcss/postcss
```

```js
// postcss.config.js
module.exports = {
  plugins: {
    '@tailwindcss/postcss': {},
  },
}
```

```css
/* app.css */
@import "tailwindcss";
```

### Controlling what gets scanned with @source

v4 scans the project automatically, starting from the current working directory. It skips files in `.gitignore`, `node_modules`, binary files, CSS files and lock files. `@source` **adds** to that detection; it does not limit it. Paths are relative to the stylesheet.

```css
@import "tailwindcss";

/* Add a path that auto-detection skips (e.g. a UI package in node_modules) */
@source "../node_modules/@my-org/ui-lib";

/* Exclude a path from scanning */
@source not "../src/components/legacy";
```

To restrict scanning, change the base path or turn auto-detection off:

```css
/* Scan from ../src instead of the working directory */
@import "tailwindcss" source("../src");
```

```css
/* No auto-detection: only the paths you list are scanned */
@import "tailwindcss" source(none);
@source "../admin";
@source "../shared";
```

To safelist classes that appear in no source file (v4.1+), use `@source inline()` (brace expansion is supported); `@source not inline()` blocks a class even if it is found:

```css
@source inline("{hover:,}bg-red-{50,{100..900..100},950}");
@source not inline("container");
```

### Importing without emitting CSS with @reference

Use `@reference` when you need access to theme values or `@apply` in a separately bundled stylesheet (Vue/Svelte `<style>` blocks, CSS modules) without duplicating Tailwind's output. Reference your main stylesheet so your own `@theme` values, utilities and variants are available; `@reference "tailwindcss"` only gives the defaults:

```css
/* components/card.css — not the main entry point */
@reference "../app.css";

.card {
  @apply rounded-lg bg-white shadow-sm dark:bg-gray-800;
}
```

## Recommended Patterns

| Scenario | Tool | Install |
|----------|------|---------|
| React + Vite | `@tailwindcss/vite` | `npm i tailwindcss @tailwindcss/vite` |
| Laravel + Vite | `@tailwindcss/vite` | `npm i tailwindcss @tailwindcss/vite` |
| PostCSS-based | `@tailwindcss/postcss` | `npm i tailwindcss @tailwindcss/postcss` |
| webpack (v4.2+) | `@tailwindcss/webpack` | `npm i tailwindcss @tailwindcss/webpack` |
| CLI only | `@tailwindcss/cli` | `npm i tailwindcss @tailwindcss/cli` |

Reference: https://tailwindcss.com/docs/installation, https://tailwindcss.com/docs/detecting-classes-in-source-files
