---
title: tsconfig for React with TypeScript 7
impact: LOW
impactDescription: "keeps a React project compiling on TypeScript 7 and with React 19 types"
tags: tsconfig, typescript-7, moduleResolution, bundler, types, strict
---

## tsconfig for React with TypeScript 7

**Impact: LOW (keeps a React project compiling on TypeScript 7 and with React 19 types)**

TypeScript 7 (the native compiler, July 2026) changes several defaults and turns options deprecated in 6.0 into hard errors. A React app built by a bundler (such as Vite) should use `module: "esnext"` with `moduleResolution: "bundler"`, keep `strict` on, list global type packages in `types` explicitly, and write `paths` without `baseUrl`. The same config also works on TypeScript 5.x and 6.x.

## Incorrect

```jsonc
// ❌ Bad
{
  "compilerOptions": {
    "target": "es5",                 // Error in TS 7: no longer supported
    "downlevelIteration": true,      // Error in TS 7: no longer supported
    "module": "umd",                 // Error in TS 7: amd, umd, systemjs, none removed
    "moduleResolution": "node",      // Error in TS 7: node/node10 and classic removed
    "esModuleInterop": false,        // Error in TS 7: cannot be set to false
    "baseUrl": "./src",              // Error in TS 7: baseUrl removed
    "paths": { "@/*": ["*"] },       // resolved against baseUrl, which is gone
    "strict": false,                 // turns off the checks every rule here relies on
    "jsx": "react"                   // classic runtime: needs React in scope in every file
  }
  // No "types": in TS 7 it defaults to [], so vite/client (import.meta.env,
  // asset imports) and test globals silently disappear
}
```

**Problems:**
- `target: es5`, `downlevelIteration`, `moduleResolution: node`/`node10`/`classic`, `module: amd`/`umd`/`systemjs`/`none` and `baseUrl` are hard errors in TypeScript 7
- `esModuleInterop` and `allowSyntheticDefaultImports` can no longer be `false`
- `types` now defaults to `[]`: ambient types from `@types/*` and tool packages are no longer picked up automatically
- `rootDir` now defaults to the folder that holds the tsconfig, so emitting builds need it set explicitly
- `strict: false` hides the null and `any` errors the React typing patterns depend on

## Correct

```jsonc
// ✅ Good: tsconfig.json for a Vite + React 19 app (TypeScript 5.x to 7.x)
{
  "compilerOptions": {
    "target": "es2022",
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "module": "esnext",
    "moduleResolution": "bundler",
    "jsx": "react-jsx",              // automatic runtime: no React import needed for JSX
    "strict": true,                  // the default in TS 7; keep it explicit for 5.x/6.x
    "verbatimModuleSyntax": true,
    "isolatedModules": true,
    "noEmit": true,                  // the bundler emits; tsc only type-checks
    "skipLibCheck": true,
    "types": ["vite/client"],        // list every global type package you rely on
    "paths": {
      "@/*": ["./src/*"]             // relative to this tsconfig, no baseUrl
    }
  },
  "include": ["src"]
}
```

```jsonc
// ✅ Test config: add the test runner's globals explicitly
{
  "extends": "./tsconfig.json",
  "compilerOptions": {
    "types": ["vite/client", "vitest/globals"]
  },
  "include": ["src", "tests"]
}
```

### Augmenting JSX types

```tsx
// ✅ src/types/jsx.d.ts (an included file). With "jsx": "react-jsx", custom elements
// are declared on react/jsx-runtime (the global JSX namespace is gone in @types/react 19).
// The import makes this file a module, so the block below augments react/jsx-runtime
// instead of replacing its declarations.
import 'react/jsx-runtime';

declare module 'react/jsx-runtime' {
  namespace JSX {
    interface IntrinsicElements {
      'chart-widget': { dataset: string; theme?: 'light' | 'dark' };
    }
  }
}
```

**Benefits:**
- Compiles unchanged on TypeScript 5.x, 6.x and 7.x
- `moduleResolution: "bundler"` matches how Vite and other bundlers resolve imports, including package `exports`
- Explicit `types` makes ambient globals deliberate instead of accidental
- `paths` relative to the tsconfig is the documented replacement for `baseUrl`
- `strict` keeps `null` refs, optional props and untyped events visible to the compiler
- TypeScript 7 ships in the `typescript` package with a `tsc` binary; `@typescript/typescript6` provides `tsc6` if a tool still needs the 6.x API

Reference: [Announcing TypeScript 7.0](https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/), [React 19 Upgrade Guide: The JSX Namespace in TypeScript](https://react.dev/blog/2024/04/25/react-19-upgrade-guide#the-jsx-namespace-in-typescript)
