---
id: v4-custom-utilities
title: V4 Custom Utilities and Variants
priority: HIGH
category: V4 & Migration
---

## Why It Matters

Tailwind v4 adds CSS-native directives for project code: `@utility` for custom utility classes and `@custom-variant` for custom variants. Write new project utilities and variants in CSS. JS plugins (official or your own `plugin()` code) still work through `@plugin`, which is a compatibility directive for existing plugins.

Before writing a custom utility, check it is not built in: v4 ships `text-balance`, `text-pretty`, `text-shadow-*` (4.1), `mask-*` (4.1), `wrap-break-word` (4.1), `scrollbar-none`/`scrollbar-thin` (4.3), `tab-*` (4.3) and more. See `v4-new-utilities`.

## Incorrect

```js
// ❌ v3 config file — not read in v4 (no auto-detection); new project code should not use it
const plugin = require('tailwindcss/plugin')

module.exports = {
  plugins: [
    plugin(function ({ addUtilities, addVariant }) {
      addUtilities({
        '.scrollbar-hide': { '-ms-overflow-style': 'none', 'scrollbar-width': 'none' },
      })
      addVariant('hocus', ['&:hover', '&:focus'])
    }),
  ],
}
```

## Correct

### Custom utilities with @utility

```css
@import "tailwindcss";

/* Simple custom utility (not built in) */
@utility content-auto {
  content-visibility: auto;
}

/* Functional utility: tabx-2, tabx-8, and bare tabx = 4 (--default needs v4.3+) */
@utility tabx-* {
  tab-size: --value(integer, --default(4));
}
```

```html
<!-- Use like any built-in utility, variants included -->
<section class="lg:content-auto">
<pre class="tabx-2">

<!-- Hiding a scrollbar is built in from v4.3: no custom utility needed -->
<div class="scrollbar-none overflow-y-auto">
```

### Custom variants with @custom-variant

```css
@import "tailwindcss";

/* Combine hover + focus into one variant */
@custom-variant hocus (&:hover, &:focus);

/* Target elements inside a specific parent */
@custom-variant sidebar-open (.sidebar-open &);

/* Dark mode scoped to a class (if you need custom selector) */
@custom-variant dark (&:where(.dark, .dark *));

/* rtl:, ltr:, aria-*, data-* and many more are built in — don't redefine them */
```

```html
<!-- hocus: applies on both hover and focus -->
<button class="hocus:bg-blue-600 hocus:text-white">

<!-- sidebar-open: applies when ancestor has .sidebar-open -->
<nav class="sidebar-open:translate-x-0 -translate-x-full">
```

### Using plugins in v4 (`@plugin`)

```bash
npm install @tailwindcss/typography @tailwindcss/forms
```

```css
/* app.css — import plugins directly in CSS */
@import "tailwindcss";
@plugin "@tailwindcss/typography";
@plugin "@tailwindcss/forms";

/* A local JS plugin written with the v3 plugin() API also loads */
@plugin "./plugins/my-plugin.js";
```

### Nesting variants in custom CSS with @variant

Use `@variant` to apply Tailwind variants inside custom CSS blocks:

```css
.my-element {
  background: white;

  /* Nest multiple variants */
  @variant dark {
    background: #1e293b;

    @variant hover {
      background: #334155;
    }
  }

  /* Single variant */
  @variant focus {
    outline: 2px solid var(--color-blue-500);
  }

  /* v4.3+: compound (either) and stacked (both) variants */
  @variant hover, focus-visible {
    background: #f1f5f9;
  }
  @variant dark:hover {
    background: #334155;
  }
}
```

### @layer components or @utility

`@layer components` is still valid in v4 for plain component classes (`.card`, `.btn`): it emits normal CSS in the components layer, so utilities override it. What changed is that classes inside `@layer utilities`/`@layer components` are no longer registered as Tailwind utilities, so they do not get variants (`hover:btn`, `lg:btn`) and are always emitted. Use `@utility` when you need that utility behaviour; it sorts by property count so other utilities can still override it:

```css
/* Plain CSS class: fine in v3 and v4, no variants */
@layer components {
  .btn {
    border-radius: 0.5rem;
    padding: 0.5rem 1rem;
    background-color: ButtonFace;
  }
}

/* Registered utility: works with variants (lg:btn), only emitted when used */
@utility btn {
  border-radius: 0.5rem;
  padding: 0.5rem 1rem;
  background-color: ButtonFace;
}
```

### Importing without emitting CSS with @reference

Use `@reference` to access theme values and utilities for `@apply` without duplicating Tailwind's output. Useful in CSS files that are not your main entry point:

```css
/* components/card.css — reference your main CSS so custom theme values resolve */
@reference "../app.css";

.card {
  @apply rounded-lg bg-white shadow-sm p-6;
}
```

## Recommended Patterns

| v3 (JS plugin API) | v4 (CSS directive) |
|--------------------|--------------------|
| `addUtilities({ '.foo': {...} })` | `@utility foo { ... }` |
| `addVariant('bar', '...')` | `@custom-variant bar (...)` |
| `@layer utilities { .foo {...} }` | `@utility foo { ... }` |
| `@layer components { .foo {...} }` | Keep as plain CSS, or `@utility foo` if it needs variants |
| Nesting variants in JS | `@variant dark { @variant hover { ... } }` |
| `require('@tailwindcss/forms')` | `@plugin "@tailwindcss/forms"` |
| `require('@tailwindcss/typography')` | `@plugin "@tailwindcss/typography"` |
| `require('./my-plugin')` | `@plugin "./my-plugin.js"` (JS plugin API still works) |
| `@import` for `@apply` access | `@reference "../app.css"` (no CSS output) |

Reference: https://tailwindcss.com/docs/adding-custom-styles
