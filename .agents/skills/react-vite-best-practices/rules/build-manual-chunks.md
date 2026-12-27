---
title: Configure Chunk Groups for Vendor Separation
impact: CRITICAL
impactDescription: "Optimal caching and parallel loading"
tags: build, chunks, vendor, optimization, rolldown, codeSplitting
---

## Configure Chunk Groups for Vendor Separation

**Impact: CRITICAL (Optimal caching and parallel loading)**

Without chunk groups, Vite bundles all vendor dependencies into a single chunk or mixes them with application code, leading to large initial downloads and poor cache efficiency. In Vite 8 (Rolldown), vendor splitting is configured with `build.rolldownOptions.output.codeSplitting.groups`.

## Incorrect

```typescript
// vite.config.ts
export default defineConfig({
  plugins: [react()],
  build: {
    // No chunk groups configured
    // All code bundled together
  },
})
```

```typescript
// ❌ Bad: Rollup-era manualChunks in Vite 8
export default defineConfig({
  build: {
    rollupOptions: {
      output: {
        // Object form is not supported anymore: the build fails
        // with "TypeError: manualChunks is not a function"
        manualChunks: {
          'vendor-react': ['react', 'react-dom'],
        },
        // The function form still runs but is deprecated
        // manualChunks(id) { if (id.includes('node_modules')) return 'vendor' },
      },
    },
  },
})
```

**Problems:**
- React, React DOM, and other vendors are bundled with application code
- When you update your app, users must re-download everything
- No parallel loading of separate chunks
- Poor long-term caching — vendor code invalidated with every app change
- The object form of `manualChunks` breaks the Vite 8 build; the function form and `build.rollupOptions` are deprecated

## Correct

```typescript
// vite.config.ts
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            // Core React - rarely changes
            {
              name: 'vendor-react',
              test: /[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/,
              priority: 30,
            },
            // Router - changes occasionally
            {
              name: 'vendor-router',
              test: /[\\/]node_modules[\\/]react-router[\\/]/,
              priority: 20,
            },
            // State management - if using one
            {
              name: 'vendor-state',
              test: /[\\/]node_modules[\\/](zustand|@tanstack)[\\/]/,
              priority: 15,
            },
            // Other node_modules
            {
              name: 'vendor',
              test: /[\\/]node_modules[\\/]/,
              priority: 10,
            },
          ],
        },
      },
    },
  },
})
```

```typescript
// vite.config.ts - Size-based splitting for large vendor groups
export default defineConfig({
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'vendor',
              test: /[\\/]node_modules[\\/]/,
              // Split the group into more chunks once it passes ~250 KB
              maxSize: 250_000,
            },
          ],
        },
      },
    },
  },
})
```

**Benefits:**
- Vendor chunks cached separately from app code
- Browser can download multiple chunks simultaneously
- App changes don't invalidate vendor cache
- Smaller, more targeted cache invalidation on updates
- `priority` decides which group wins when a module matches more than one `test`

> **Note:** `codeSplitting` replaces `manualChunks`, and when both are set Rolldown ignores its older `advancedChunks` option. Groups also accept `minSize`, `maxSize`, `minShareCount` and a function `name`. Use `[\\/]` in `test` patterns so they match on both POSIX and Windows paths.

Reference: [Vite Build - Chunking Strategy](https://vite.dev/guide/build.html#chunking-strategy) | [Rolldown codeSplitting](https://rolldown.rs/reference/OutputOptions.codeSplitting) | [Vite 8 Migration](https://vite.dev/guide/migration)
