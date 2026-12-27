---
id: v4-theme-configuration
title: V4 Theme Configuration with @theme
priority: HIGH
category: V4 & Migration
---

## Why It Matters

In Tailwind v4, theme customisation happens in CSS using the `@theme` directive. Values defined in `@theme` become both CSS custom properties and Tailwind utility classes automatically — no JavaScript configuration required. A legacy `tailwind.config.js` is no longer detected; it only loads if you add `@config "./tailwind.config.js";`, and its `corePlugins`, `safelist` and `separator` options are not supported. Use it as a migration bridge, not for new code.

## Incorrect

```js
// ❌ tailwind.config.js is not read in v4 (unless loaded with @config)
module.exports = {
  theme: {
    extend: {
      colors: { brand: '#3b82f6' },
      fontFamily: { display: ['Satoshi', 'sans-serif'] },
    },
  },
}
```

## Correct

### Extend the default theme

```css
/* app.css */
@import "tailwindcss";

@theme {
  /* Colors — generates bg-brand-*, text-brand-*, border-brand-* etc. */
  --color-brand-500: #3b82f6;
  --color-brand-600: #2563eb;

  /* Fonts — generates font-display, font-mono etc. */
  --font-display: "Satoshi", sans-serif;
  --font-sans: "Inter", sans-serif;

  /* Breakpoints — generates 3xl:* variant */
  --breakpoint-3xl: 1920px;

  /* Spacing — generates p-18, m-18, w-18 etc. */
  --spacing-18: 4.5rem;

  /* Shadows — generates shadow-soft */
  --shadow-soft: 0 4px 20px rgba(0, 0, 0, 0.08);

  /* Custom animations */
  --animate-fade-in: fade-in 0.3s ease-out;

  @keyframes fade-in {
    from { opacity: 0; }
    to   { opacity: 1; }
  }
}
```

### Override an entire namespace (remove defaults)

```css
@import "tailwindcss";

@theme {
  /* Reset all default colors, then define only yours */
  --color-*: initial;
  --color-white: #fff;
  --color-black: #000;
  --color-primary: #3f3cbb;
  --color-secondary: #121063;
}
```

### Use theme values in arbitrary utilities

```html
<!-- Generated utility class -->
<div class="bg-brand-500 font-display shadow-soft">

<!-- Or reference the CSS variable directly (v4 shorthand for bg-[var(--color-brand-500)]) -->
<div class="bg-(--color-brand-500)">
```

### Variables that point at other variables: @theme inline

```css
@theme inline {
  /* the utility uses var(--font-inter) itself, not var(--font-sans) */
  --font-sans: var(--font-inter);
}
```

### Share a theme across projects

```css
/* packages/brand/theme.css */
@theme {
  --color-brand-500: #3b82f6;
  --font-display: "Satoshi", sans-serif;
}
```

```css
/* app.css in each project */
@import "tailwindcss";
@import "../brand/theme.css";
```

### Reference theme variables in custom CSS

```css
.my-component {
  color: var(--color-brand-500);
  font-family: var(--font-display);
  padding: var(--spacing-18);
}

/* theme() still works for media queries, with the variable name (v3 dot notation is deprecated) */
@media (width >= theme(--breakpoint-xl)) {
  .my-component { padding: --spacing(8); }
}
```

## Recommended Patterns

| v3 config | v4 @theme equivalent |
|-----------|---------------------|
| `colors.brand` | `--color-brand-*` |
| `fontFamily.display` | `--font-display` |
| `screens['3xl']` | `--breakpoint-3xl` |
| `spacing['18']` | `--spacing-18` |
| `boxShadow.soft` | `--shadow-soft` |
| `keyframes` + `animation` | `--animate-*` + `@keyframes` inside `@theme` |
| `presets: [require('...')]` | `@import` a shared CSS file that holds an `@theme` block |

Reference: https://tailwindcss.com/docs/theme
