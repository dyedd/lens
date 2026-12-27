# Tailwind CSS Best Practices

Patterns and conventions for effective Tailwind CSS usage.

## Overview

Version 2.0.0 (November 2026). Written for Tailwind CSS v4 (tested on 4.3); v3.4 is kept as legacy, with a full v3 → v4 migration path. 30 rules across 5 categories.

This skill provides guidance for:
- Mobile-first responsive design
- Dark mode implementation (v4 default `prefers-color-scheme`, class toggle via `@custom-variant`)
- Component styling patterns
- Tailwind configuration (v4 `@theme`, v3 legacy config)
- V4 migration from v3
- Utilities added in v4.1–4.3

## Categories

### 1. Responsive Design (Critical, 6 rules)
Mobile-first approach, breakpoints, container queries and responsive layouts.

### 2. Dark Mode (Critical, 6 rules)
Setup, styling, and system preference handling.

### 3. Component Patterns (High, 7 rules)
Conditional classes, variants, and reusable patterns.

### 4. Custom Configuration — v3 legacy (High, 6 rules)
Colors, fonts, spacing, plugins and presets via `tailwind.config.js`, each with its v4 equivalent.

### 5. V4 & Migration (High, 5 rules)
v4 installation, `@theme` configuration, `@utility`/`@custom-variant`, v3-to-v4 migration, and v4.1–4.3 built-in utilities.

## Quick Start

```tsx
// cn utility for conditional classes
import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

// Usage
<button
  className={cn(
    'px-4 py-2 rounded-md font-medium',
    variant === 'primary' && 'bg-blue-600 text-white',
    variant === 'secondary' && 'bg-gray-100 text-gray-900',
  )}
>
  Click me
</button>
```

## Usage

This skill triggers automatically when:
- Writing Tailwind classes
- Implementing responsive designs
- Setting up dark mode
- Configuring Tailwind
- Migrating from v3 to v4

## References

- [Tailwind CSS Documentation](https://tailwindcss.com/docs)
- [Tailwind CSS v4 Upgrade Guide](https://tailwindcss.com/docs/upgrade-guide)
