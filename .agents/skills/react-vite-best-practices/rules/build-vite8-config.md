---
title: Use Vite 8 Config Names (Rolldown and Oxc)
impact: CRITICAL
impactDescription: "Avoids broken builds and silently ignored options"
tags: build, vite8, rolldown, oxc, migration, react-compiler
---

## Use Vite 8 Config Names (Rolldown and Oxc)

**Impact: CRITICAL (Avoids broken builds and silently ignored options)**

Vite 8 replaces esbuild and Rollup with one bundler, Rolldown, and the Oxc compiler. Old option names still run through a compatibility layer, but some are removed, some are deprecated, and some are silently ignored. Use the Vite 8 names so the config does what it says.

## Incorrect

```typescript
// ❌ Bad: Vite 7-era config on Vite 8
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tsconfigPaths from 'vite-tsconfig-paths'

export default defineConfig({
  plugins: [
    // plugin-react 6 has no babel option: this is ignored, the compiler never runs
    react({ babel: { plugins: ['babel-plugin-react-compiler'] } }),
    // Extra plugin for tsconfig "paths"
    tsconfigPaths(),
  ],

  // Deprecated: converted to `oxc` internally
  esbuild: {
    jsxInject: `import React from 'react'`,
  },

  optimizeDeps: {
    // Deprecated: converted to `rolldownOptions` internally
    esbuildOptions: {
      define: { global: 'globalThis' },
    },
  },

  build: {
    // Deprecated alias of `rolldownOptions`
    rollupOptions: {
      output: {
        // Object form is not supported: the build fails
        manualChunks: { vendor: ['react', 'react-dom'] },
      },
    },
  },
})
```

**Problems:**
- `manualChunks` object form fails the build (`manualChunks is not a function`)
- `react({ babel })` is ignored by `@vitejs/plugin-react` 6, so the React Compiler is never applied and no warning is shown
- `esbuild`, `optimizeDeps.esbuildOptions` and `build.rollupOptions` are deprecated and will be removed
- An extra plugin for tsconfig paths duplicates a built-in feature

## Correct

```typescript
// ✅ Good: vite.config.ts with Vite 8 names
import { defineConfig } from 'vite'
import babel from '@rolldown/plugin-babel'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [
    react(),
    // React Compiler (opt-in): Babel runs only through @rolldown/plugin-babel
    babel({ presets: [reactCompilerPreset()] }),
  ],

  resolve: {
    // Built-in tsconfig "paths" support (off by default)
    tsconfigPaths: true,
  },

  // Oxc replaces esbuild for JS/TS/JSX transforms
  oxc: {
    jsxInject: `import React from 'react'`,
  },

  optimizeDeps: {
    rolldownOptions: {
      transform: {
        define: { global: 'globalThis' },
      },
    },
  },

  server: {
    // Browser console logs and errors printed in the terminal
    forwardConsole: true,
  },

  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'vendor-react',
              test: /[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/,
              priority: 20,
            },
            { name: 'vendor', test: /[\\/]node_modules[\\/]/, priority: 10 },
          ],
        },
        minify: {
          compress: { dropConsole: true },
        },
      },
    },
  },
})
```

```bash
# React Compiler through Babel
npm install -D @rolldown/plugin-babel @babel/core babel-plugin-react-compiler
```

```typescript
// ✅ Also: experimental Rust React Compiler (no Babel)
// needs @vitejs/plugin-react 6.1+ and oxc-transform-react 0.152+ (required from 6.1.2)
// npm install -D oxc-transform-react
export default defineConfig({
  plugins: [react({ compiler: true })],
})
```

**Benefits:**
- No deprecation paths left to break on the next major
- React Fast Refresh runs on Oxc; Babel is installed only when the React Compiler needs it
- `resolve.tsconfigPaths` resolves tsconfig aliases in dev and build without an extra plugin
- `server.forwardConsole` shows browser errors in the terminal (it turns on by itself when a coding agent is detected)

| Vite 7 | Vite 8 |
|--------|--------|
| `build.rollupOptions` | `build.rolldownOptions` |
| `output.manualChunks` | `output.codeSplitting.groups` |
| `esbuild` | `oxc` |
| `esbuild.drop` | `build.rolldownOptions.output.minify.compress.dropConsole` / `dropDebugger` |
| `optimizeDeps.esbuildOptions` | `optimizeDeps.rolldownOptions` |
| `vite-tsconfig-paths` plugin | `resolve.tsconfigPaths: true` |
| `react({ babel })` | `babel({ presets: [reactCompilerPreset()] })` from `@rolldown/plugin-babel` |

Reference: [Vite 8 Migration](https://vite.dev/guide/migration) | [Announcing Vite 8](https://vite.dev/blog/announcing-vite8) | [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/tree/main/packages/plugin-react)
