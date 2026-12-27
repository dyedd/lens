---
id: v4-migration
title: Migrating from Tailwind v3 to v4
priority: HIGH
category: V4 & Migration
---

## Why It Matters

Tailwind v4 is a full rewrite with a CSS-first architecture. Most v3 projects can be upgraded automatically using the official upgrade tool, but understanding the breaking changes prevents surprises and helps when the tool cannot auto-migrate everything.

## Step 1 — Run the Upgrade Tool

Always start here. It handles most of the migration automatically:

```bash
npx @tailwindcss/upgrade
```

This will:
- Update dependencies (`tailwindcss`, add `@tailwindcss/vite` or `@tailwindcss/postcss`)
- Convert `tailwind.config.js` → `@theme {}` in CSS
- Rename deprecated utilities in template files
- Replace `@tailwind` directives with `@import "tailwindcss"`

> Requires Node.js 20+.

## Step 2 — Manual Changes

The upgrade tool handles most cases, but verify these manually:

### 1. Remove `tailwind.config.js` — use `@theme {}` in CSS

```js
// ❌ Before (v3)
module.exports = {
  content: ['./resources/**/*.{blade.php,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: { brand: '#3b82f6' },
      fontFamily: { display: ['Satoshi', 'sans-serif'] },
    },
  },
  plugins: [require('@tailwindcss/forms')],
}
```

```css
/* ✅ After (v4) — app.css */
@import "tailwindcss";
@plugin "@tailwindcss/forms";

/* darkMode: 'class' → v4 dark: defaults to prefers-color-scheme, so keep the toggle working: */
@custom-variant dark (&:where(.dark, .dark *));

@theme {
  --color-brand: #3b82f6;
  --font-display: "Satoshi", sans-serif;
}
```

`content` is gone: templates are detected automatically. Add anything outside the project scan with `@source` (see `v4-installation`).

### 2. Replace `@tailwind` directives

```css
/* ❌ v3 */
@tailwind base;
@tailwind components;
@tailwind utilities;

/* ✅ v4 */
@import "tailwindcss";
```

### 3. Renamed utilities — update in all template files

| v3 class | v4 class | Change |
|----------|----------|--------|
| `shadow-sm` | `shadow-xs` | Scale shifted down |
| `shadow` | `shadow-sm` | Bare → named |
| `drop-shadow-sm` | `drop-shadow-xs` | Scale shifted down |
| `drop-shadow` | `drop-shadow-sm` | Bare → named |
| `blur-sm` | `blur-xs` | Scale shifted down |
| `blur` | `blur-sm` | Bare → named |
| `backdrop-blur-sm` | `backdrop-blur-xs` | Scale shifted down |
| `backdrop-blur` | `backdrop-blur-sm` | Bare → named |
| `rounded-sm` | `rounded-xs` | Scale shifted down |
| `rounded` | `rounded-sm` | Bare → named |
| `outline-none` | `outline-hidden` | `outline-none` now means `outline-style: none` |
| `ring` | `ring-3` | Bare `ring` is now 1px |

Bare `shadow`, `rounded`, `blur` and `ring` still compile in v4 but give a different (smaller) result, so a missed rename changes the look silently.

`outline` now sets a 1px width, and `outline-<number>` sets `outline-style: solid` itself: `outline outline-2` becomes `outline-2`.

### 4. Removed deprecated utilities

| v3 class | v4 replacement |
|----------|----------------|
| `bg-opacity-*` | Opacity modifier: `bg-black/50` |
| `text-opacity-*` | `text-black/50` |
| `border-opacity-*` | `border-black/50` |
| `divide-opacity-*` | `divide-black/50` |
| `ring-opacity-*` | `ring-black/50` |
| `placeholder-opacity-*` | `placeholder-black/50` |
| `flex-shrink-*` | `shrink-*` |
| `flex-grow-*` | `grow-*` |
| `overflow-ellipsis` | `text-ellipsis` |
| `decoration-slice` | `box-decoration-slice` |
| `decoration-clone` | `box-decoration-clone` |

The `*-opacity-*` utilities produce no CSS in v4. The others are listed as removed in the upgrade guide; some still compile as aliases in 4.3, but do not rely on that.

### 5. Changed defaults

| Area | v3 | v4 | Keep v3 look |
|------|----|----|--------------|
| `border`, `divide` colour | `gray-200` | `currentColor` | Add a colour (`border-gray-200`) |
| `ring` width / colour | 3px, `blue-500` | 1px, `currentColor` | `ring-3 ring-blue-500` |
| Placeholder colour | `gray-400` | Current text colour at 50% | `placeholder:text-gray-400` or a base style |
| `<button>` cursor | `pointer` | `default` | Base style below |
| `<dialog>` margin | Centred | Reset | `dialog { margin: auto; }` in `@layer base` |
| `hidden` attribute | Overridden by `block`/`flex` | Wins over display classes | Remove `hidden` to show the element |
| `hover:` | Applies on touch too | Only inside `@media (hover: hover)` | `@custom-variant hover (&:hover);` |
| `transition`, `transition-colors` | No `outline-color` | Include `outline-color` | Set outline colour in both states |

```css
/* Restore v3 border colour and button cursor if a page depends on them */
@layer base {
  *,
  ::after,
  ::before,
  ::backdrop,
  ::file-selector-button {
    border-color: var(--color-gray-200, currentColor);
  }

  button:not(:disabled),
  [role="button"]:not(:disabled) {
    cursor: pointer;
  }
}
```

### 6. Selector and syntax changes

```html
<!-- space-x/space-y and divide-x/divide-y now target > :not(:last-child) (margin-bottom / border-bottom).
     If inline children or child margins break, switch to flex/grid + gap -->
<div class="flex flex-col gap-4">

<!-- Variant stacking now reads left to right -->
<ul class="py-4 first:*:pt-0">   <!-- ❌ v3 -->
<ul class="py-4 *:first:pt-0">   <!-- ✅ v4 -->

<!-- CSS variable shorthand uses parentheses -->
<div class="bg-[--brand-color]">  <!-- ❌ v3 -->
<div class="bg-(--brand-color)">  <!-- ✅ v4 -->

<!-- Important modifier goes at the end (leading ! is deprecated) -->
<div class="!flex">   <!-- ❌ v3 -->
<div class="flex!">   <!-- ✅ v4 -->

<!-- Prefix looks like a variant and always comes first -->
<div class="tw:flex tw:hover:bg-red-600">
```

```css
/* v4 prefix setup: theme variables are written without it */
@import "tailwindcss" prefix(tw);
```

Gradient variants no longer reset the whole gradient: use `via-none` to drop a middle stop in a variant (`dark:via-none`).

### 7. Transform utilities — individual properties

```html
<!-- ❌ v3 -->
<button class="scale-150 focus:transform-none">
<button class="transition-[opacity,transform] hover:scale-150">

<!-- ✅ v4 -->
<button class="scale-150 focus:scale-none">
<button class="transition-[opacity,scale] hover:scale-150">
```

### 8. Grid and object-position arbitrary values — underscores instead of commas

```html
<!-- ❌ v3 -->
<div class="grid-cols-[max-content,auto]">

<!-- ✅ v4 -->
<div class="grid-cols-[max-content_auto]">
```

### 9. `theme()` → CSS variables

```css
/* ❌ v3 dot notation (deprecated in v4) */
.my-class { background-color: theme(colors.red.500); }

/* ✅ v4 */
.my-class { background-color: var(--color-red-500); }

/* Where theme() is still needed (media queries), use the variable name */
@media (width >= theme(--breakpoint-xl)) { /* ... */ }
```

In JavaScript, `resolveConfig` is gone: read values with `getComputedStyle(document.documentElement).getPropertyValue('--shadow-xl')` or pass `var(--color-blue-500)` directly.

### 10. JS config and JS plugins

A `tailwind.config.js` is no longer detected automatically. While migrating you can load it explicitly; `corePlugins`, `safelist` and `separator` are not supported:

```css
@import "tailwindcss";
@config "../../tailwind.config.js";

/* safelist → @source inline() */
@source inline("{hover:,}bg-red-{100..900..100}");
```

JS plugins still load with `@plugin` (package name or local path). For project-specific code, prefer CSS directives:

```js
// v3 — tailwind.config.js
plugins: [
  plugin(({ addUtilities, addVariant }) => {
    addUtilities({ '.content-auto': { 'content-visibility': 'auto' } })
    addVariant('hocus', ['&:hover', '&:focus'])
  }),
]
```

```css
/* ✅ v4 — app.css */
@utility content-auto {
  content-visibility: auto;
}

@custom-variant hocus (&:hover, &:focus);

/* or keep an existing JS plugin as-is */
@plugin "./plugins/legacy-plugin.js";
```

### 11. `@layer utilities` → `@utility`

```css
/* ❌ v3 — no longer registers a utility (no variants) */
@layer utilities {
  .content-auto { content-visibility: auto; }
}

/* ✅ v4 */
@utility content-auto {
  content-visibility: auto;
}
```

`@layer components` with plain classes (`.btn`, `.card`) still works as normal CSS. Move a class to `@utility` only if you need variants such as `lg:btn` on it. `container` options (`center`, `padding`) are gone: customise with `@utility container { margin-inline: auto; padding-inline: 2rem; }`.

### 12. `@apply` in Vue/Svelte/CSS modules

Separately bundled styles cannot see your theme. Add `@reference "../../app.css";` at the top of the `<style>` block.

### 13. Preprocessors and browsers

- Sass, Less and Stylus are not supported with v4.
- v4 needs Safari 16.4+, Chrome 111+, Firefox 128+. Stay on v3.4 if you must support older browsers.

### 14. Plugins removed in v4 (built into core)

These v3 plugins are no longer needed — their features are native in v4:

| v3 Plugin | v4 Status |
|-----------|-----------|
| `@tailwindcss/aspect-ratio` | Native `aspect-*` utilities |
| `@tailwindcss/container-queries` | Native `@container` support with `@min-*`/`@max-*` range variants |

## Step 3 — New v4 Features to Adopt

These are new in v4 — not breaking changes, but worth adopting:

```html
<!-- Dynamic values — no config needed -->
<div class="grid-cols-15 px-17 w-23">

<!-- 3D transforms -->
<div class="perspective-distant rotate-x-12 transform-3d">

<!-- Composable variants -->
<div class="group-has-focus:opacity-100">

<!-- not-* variant -->
<div class="not-hover:opacity-50">

<!-- inert variant -->
<div class="inert:opacity-30">

<!-- field-sizing for auto-growing inputs -->
<textarea class="field-sizing-content">

<!-- starting: variant for CSS @starting-style (animate initial appearance) -->
<div popover class="transition-discrete starting:open:opacity-0 open:opacity-100">

<!-- forced-colors: variant for Windows High Contrast accessibility -->
<input type="checkbox" class="appearance-none forced-colors:appearance-auto">

<!-- color-mix for opacity modifiers (works with CSS variables) -->
<div class="bg-blue-500/50">
  <!-- v4 uses color-mix(in oklab, ...) under the hood -->

<!-- @variant directive for nesting variants in custom CSS -->
```

For 4.1-4.3 additions (text shadows, masks, scrollbars, logical properties and more) see `v4-new-utilities`.

```css
/* Nest variants in custom CSS */
.my-card {
  background: white;
  @variant dark {
    background: #1e293b;
    @variant hover {
      background: #334155;
    }
  }
}
```

## Checklist

- [ ] Confirm target browsers: Safari 16.4+, Chrome 111+, Firefox 128+ (else stay on v3.4)
- [ ] Run `npx @tailwindcss/upgrade` on a new branch (Node.js 20+) and review the diff
- [ ] Replace `@tailwind` directives with `@import "tailwindcss"`
- [ ] Move `tailwind.config.js` into `@theme {}` (or load it with `@config` for now)
- [ ] Rename: shadow, drop-shadow, blur, backdrop-blur, rounded, outline-none, ring
- [ ] Remove `*-opacity-*`, `flex-shrink-*`, `flex-grow-*`, `overflow-ellipsis`, `decoration-slice/clone`
- [ ] Add explicit colours to bare `border`, `divide` and `ring`
- [ ] Check placeholders, button cursor, `<dialog>` margins, `hidden` attribute
- [ ] Check `space-*`/`divide-*` layouts and touch-only `hover:` behaviour
- [ ] Reverse stacked variants (`first:*:` → `*:first:`); `!flex` → `flex!`; `tw-` prefix → `tw:`
- [ ] `bg-[--var]` → `bg-(--var)`; grid/object arbitrary commas → underscores
- [ ] Fix transform utilities: `transform-none` → individual resets
- [ ] `theme(colors.x)` → `var(--color-x)`; `resolveConfig` → CSS variables
- [ ] `safelist` → `@source inline()`; drop `corePlugins`, `separator`
- [ ] `@layer utilities` classes → `@utility`
- [ ] Switch plugins to `@plugin` imports in CSS
- [ ] Remove `@tailwindcss/aspect-ratio` and `@tailwindcss/container-queries` plugins (now in core)
- [ ] Add `@reference` to Vue/Svelte/CSS module styles that use `@apply`
- [ ] If the app has a manual dark mode toggle, add `@custom-variant dark (&:where(.dark, .dark *));` (v4 `dark:` defaults to `prefers-color-scheme`)
- [ ] Run `npm run build` and check for warnings

Reference: https://tailwindcss.com/docs/upgrade-guide
