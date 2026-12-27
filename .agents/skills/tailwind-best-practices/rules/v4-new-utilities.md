---
id: v4-new-utilities
title: V4.1–4.3 Built-in Utilities and Variants
priority: HIGH
category: V4 & Migration
---

## Why It Matters

Tailwind v4.1, v4.2 and v4.3 added utilities that projects used to write by hand or pull in from plugins: text shadows, masks, scrollbar styling, logical properties and more. Writing a custom `@utility` or plugin for one of these duplicates the core and can clash with its class names. Check the installed version (`npm ls tailwindcss`) before using them: each needs at least the version shown.

## Incorrect

```css
/* ❌ Hand-written utilities that v4.1+ already ships */
@utility text-shadow-lg {
  text-shadow: 0 4px 8px rgb(0 0 0 / 0.1);
}

@utility scrollbar-hide {
  scrollbar-width: none;
}

@utility break-anywhere {
  overflow-wrap: anywhere;
}
```

```html
<!-- ❌ Physical sides where the layout should follow writing direction -->
<div class="mt-6 mb-2 border-t">
```

## Correct

### v4.1

```html
<!-- Text shadows: size, colour, size/opacity -->
<h1 class="text-shadow-lg text-shadow-sky-300">Title</h1>
<h2 class="text-shadow-lg/20">Subtle</h2>

<!-- Masks: per side, radial, composable -->
<img class="mask-b-from-80%" src="photo.jpg" alt="">
<div class="mask-l-from-50% mask-l-to-90% mask-radial-from-70% mask-radial-to-85%">

<!-- Long words and URLs -->
<p class="wrap-break-word">https://example.com/a/very/long/path</p>
<div class="flex"><p class="wrap-anywhere">No min-w-0 needed in flex</p></div>

<!-- Coloured drop shadow -->
<svg class="drop-shadow-indigo-500/50">

<!-- Pointer type: bigger targets on touch screens -->
<button class="p-2 pointer-coarse:p-4">
<div class="any-pointer-fine:hidden">

<!-- Alignment -->
<div class="flex items-baseline-last">
<div class="flex justify-center-safe overflow-x-auto">

<!-- Variants -->
<input class="border user-invalid:border-red-500 user-valid:border-green-500">
<details class="details-content:mt-3">
<div class="hidden noscript:block">Please enable JavaScript</div>
<div class="shadow-lg inverted-colors:shadow-none">
```

```css
/* Safelist / block classes without a config file */
@source inline("{hover:,}bg-red-{50,{100..900..100},950}");
@source not inline("container");
```

### v4.2

```html
<!-- New palettes: mauve, olive, mist, taupe (50–950) -->
<div class="bg-mauve-950 text-mauve-100">
<div class="border border-mist-200 bg-olive-100 text-taupe-950">

<!-- Logical spacing and borders (block-start / block-end) -->
<div class="mbs-6 mbe-2 pbs-4 pbe-8 border-bs border-be-2">
<div class="scroll-mbs-4 scroll-pbs-12">

<!-- Logical sizing -->
<div class="inline-full block-64 max-inline-lg min-block-24">

<!-- Logical inset (inset-s/inset-e replace the now-deprecated start-*/end-*) -->
<div class="absolute inset-s-0 inset-e-4 inset-bs-2">

<!-- OpenType features without a dedicated utility -->
<span class='font-features-["tnum"]'>
```

webpack projects can use the `@tailwindcss/webpack` loader (v4.2+).

### v4.3

```html
<!-- Scrollbars: width, colours (with opacity), gutter -->
<div class="overflow-auto scrollbar-thin scrollbar-thumb-sky-700 scrollbar-track-sky-100">
<div class="overflow-auto scrollbar-none">
<div class="overflow-auto scrollbar-gutter-stable">

<!-- Size container: height-based cqb/cqh units work inside -->
<div class="@container-size h-96">
  <div class="h-[50cqb]">

<!-- Zoom and tab size -->
<div class="zoom-75">
<pre class="tab-2">
```

```css
/* Compound and stacked @variant in custom CSS */
.button {
  background: var(--color-sky-500);

  @variant hover, focus {
    background: var(--color-sky-600);
  }

  @variant dark:hover {
    background: var(--color-sky-700);
  }
}

/* --default(): a functional utility that also works bare (tabx = 4) */
@utility tabx-* {
  tab-size: --value(integer, --default(4));
}
```

## Recommended Patterns

| Instead of | Use | Since |
|------------|-----|-------|
| Custom `text-shadow-*` utility or plugin | `text-shadow-<size>`, `text-shadow-<color>`, `/opacity` | 4.1 |
| `mask-image` arbitrary values | `mask-{t,r,b,l}-from/to-*`, `mask-radial-*` | 4.1 |
| `break-words` + `min-w-0` hacks | `wrap-break-word`, `wrap-anywhere` | 4.1 |
| `@media (pointer: coarse)` in CSS | `pointer-coarse:`, `pointer-fine:`, `any-pointer-*:` | 4.1 |
| `invalid:` (fires before typing) | `user-invalid:`, `user-valid:` | 4.1 |
| `safelist` in JS config | `@source inline()` / `@source not inline()` | 4.1 |
| `mt-*`/`mb-*`, `start-*`/`end-*` in direction-aware layouts | `mbs-*`/`mbe-*`, `inset-s-*`/`inset-e-*` | 4.2 |
| `font-[font-feature-settings:...]` | `font-features-[...]` | 4.2 |
| `scrollbar-hide` utility, `tailwind-scrollbar` plugin | `scrollbar-none`, `scrollbar-thin`, `scrollbar-thumb-*`, `scrollbar-track-*` | 4.3 |
| `[scrollbar-gutter:stable]` | `scrollbar-gutter-stable` | 4.3 |
| Custom `tab-size` utility | `tab-*` | 4.3 |
| Repeating a block per variant | `@variant hover, focus { }` / `@variant dark:hover { }` | 4.3 |

Reference: https://tailwindcss.com/blog/tailwindcss-v4-1, https://tailwindcss.com/blog/tailwindcss-v4-3 (covers v4.2 too)
