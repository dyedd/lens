# Rule Sections

## Priority Levels

| Level | Description | When to Apply |
|-------|-------------|---------------|
| CRITICAL | Essential for any Tailwind project | Always |
| HIGH | Important patterns for maintainable code | Most projects |
| MEDIUM | Advanced patterns and optimizations | When scaling |
| LOW | Edge cases and specialized needs | Specific use cases |

## Section Overview

Examples are written for Tailwind CSS v4 unless marked v3 (legacy).

### Responsive Design (CRITICAL)
Rules for mobile-first responsive design patterns. These are fundamental to creating adaptive layouts that work across all device sizes. Includes breakpoint usage, container queries (built in from v4 with `@min-*`/`@max-*` range variants and, from v4.3, `@container-size`; a plugin in v3), fluid typography, and responsive grid systems.

**Focus:** Mobile-first approach, breakpoint ordering, fluid scaling
**Impact:** User experience on all devices, accessibility, performance
**Rules:** `resp-mobile-first`, `responsive-breakpoint-order`, `responsive-container-queries`, `responsive-fluid-typography`, `responsive-aspect-ratio`, `responsive-grid-system`

### Dark Mode (CRITICAL)
Rules for implementing dark mode support. In v4 the `dark:` variant follows `prefers-color-scheme` by default; a manual toggle needs `@custom-variant dark (&:where(.dark, .dark *));` (or a data-attribute selector). v3 uses `darkMode` in `tailwind.config.js`. Covers setup strategies, color schemes, transitions, custom color palettes for dual-theme support, and `@variant dark {}` for nesting in custom CSS.

**Focus:** Theme strategies, color management, smooth transitions
**Impact:** User preference support, reduced eye strain, modern UX
**Rules:** `dark-setup`, `dark-class-strategy`, `dark-media-strategy`, `dark-color-scheme`, `dark-custom-colors`, `dark-transitions`

### Component Patterns (HIGH)
Rules for building reusable, consistent components. Essential patterns for buttons, forms, cards, tables, modals, and navigation. Includes conditional class handling with clsx/cn utility for clean, maintainable component code.

**Focus:** Reusable patterns, consistent styling, component composition
**Impact:** Code maintainability, design consistency, development speed
**Rules:** `comp-clsx-cn`, `component-btn-variants`, `component-card-patterns`, `component-form-elements`, `component-modals`, `component-navigation`, `component-tables`

### Custom Configuration — v3 legacy (HIGH)
Rules for extending Tailwind's v3 theme via `tailwind.config.js`. Covers extending vs overriding, custom colors with proper scales, font families with fallbacks, custom spacing values, plugin usage, and preset sharing across projects. Each rule ends with its v4 equivalent (`@theme`, `@plugin`, a shared theme CSS file). **For v4 projects, start with V4 & Migration.**

**Focus:** Theme extension, design system integration, configuration patterns
**Impact:** Design system alignment, team consistency, flexibility
**Rules:** `config-extend-theme`, `config-custom-colors`, `config-custom-fonts`, `config-custom-spacing`, `config-plugins`, `config-presets`

### V4 & Migration (HIGH)
Rules for Tailwind CSS v4 — a CSS-first rewrite that replaces `tailwind.config.js` with `@theme {}` in CSS (a legacy JS config can still be loaded with `@config`, and JS plugins with `@plugin`). Covers installation with the Vite/PostCSS/CLI/webpack integrations, theme configuration with `@theme`, custom utilities with `@utility` and `@custom-variant`, the `@variant` directive for nesting, `@reference` for non-emitting imports, `@source` for adding, excluding and safelisting sources, the full v3 → v4 migration path (renames, removals, changed defaults), and the utilities added in v4.1–4.3 (text shadows, masks, pointer variants, logical properties, scrollbars and more).

**Focus:** CSS-first configuration, v4 setup, v3→v4 migration path, new CSS features
**Impact:** Modern tooling, zero-JS config, access to new v4 features
**Rules:** `v4-installation`, `v4-theme-configuration`, `v4-custom-utilities`, `v4-migration`, `v4-new-utilities`
