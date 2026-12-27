# React + Vite Best Practices v3.0.1

Performance optimization guide for React applications built with Vite.

Targets Vite 8.x (Rolldown bundler, Oxc compiler), @vitejs/plugin-react 6 and React 19. Updated November 2026.

## Overview

- Build optimization (Vite 8 config names, codeSplitting chunk groups, minification with OXC, tree shaking, compression)
- Code splitting (React.lazy, Suspense, dynamic imports, prefetch hints)
- Development performance (dependency prebundling, HMR, Fast Refresh)
- Asset handling (images, SVGs, fonts, public directory)
- Environment configuration (VITE_ prefix, modes, secrets)
- Bundle analysis (rollup-plugin-visualizer)
- 24 rules across 6 categories

## Categories

### 1. Build Optimization (Critical)
Vite 8 config names, chunk groups, minification, build targets, sourcemaps, tree shaking, compression, asset hashing.

### 2. Code Splitting (Critical)
Route-based lazy loading, Suspense boundaries, dynamic imports, component lazy loading, prefetch hints.

### 3. Development (High)
Dependency prebundling, React Fast Refresh, HMR configuration.

### 4. Asset Handling (High)
Image optimization, SVG components, font loading, public directory usage.

### 5. Environment Config (Medium)
VITE_ prefix, mode-specific env files, sensitive data protection.

### 6. Bundle Analysis (Medium)
Bundle visualization with rollup-plugin-visualizer.

## Usage

```
Optimize this Vite build config
Review code splitting in my React app
Set up lazy loading for routes
Analyze my bundle size
```

## References

- [Vite Documentation](https://vite.dev)
- [React Documentation](https://react.dev)
- [Rolldown Documentation](https://rolldown.rs)
- [Vite 8 Migration](https://vite.dev/guide/migration)
