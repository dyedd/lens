# TypeScript React Patterns v2.1.0

Type-safe React with TypeScript. Targets React 19.x (@types/react 19) and TypeScript 5.x–7.x. Updated November 2026.

## Overview

- Component typing (props interface, children, ref as a prop, polymorphic, rest props)
- Hook typing (useState, useRef, useReducer, useCallback, useMemo, useActionState, useOptimistic, use, useEffectEvent, custom hooks)
- Event handling (form, click, keyboard events)
- Ref typing (DOM elements, callback refs, useImperativeHandle)
- Generic components (list, select, table, constraints)
- Context & state (typed provider, useReducer with discriminated unions)
- Utility types (ComponentProps, Pick/Omit, discriminated unions, tsconfig for TypeScript 7)
- 36 rules across 7 categories

## Categories

### 1. Component Typing (Critical)
Props interface, children types, default props, ref as a prop (replacing forwardRef), polymorphic, FC vs function, display name, rest props.

### 2. Hook Typing (Critical)
useState, useRef, useReducer, useCallback, useMemo, useContext, custom hooks, generic hooks, useActionState/useOptimistic/use, useEffectEvent.

### 3. Event Handling (High)
Handler types, click events, form events, keyboard events.

### 4. Ref Typing (High)
DOM element refs, callback refs, useImperativeHandle.

### 5. Generic Components (Medium)
Generic list, select, table, constraints with extends/keyof.

### 6. Context & State (Medium)
Typed context creation, provider pattern, context with useReducer.

### 7. Utility Types (Low)
ComponentPropsWithoutRef, Pick/Omit/Partial, discriminated unions, tsconfig for TypeScript 7.

## Usage

```
Type this React component properly
Fix TypeScript errors in my React code
Create a generic table component
Set up typed Context with useReducer
```

## References

- [React TypeScript Cheatsheet](https://react-typescript-cheatsheet.netlify.app)
- [React + TypeScript Guide](https://react.dev/learn/typescript)
- [React 19 Upgrade Guide](https://react.dev/blog/2024/04/25/react-19-upgrade-guide)
- [Announcing TypeScript 7.0](https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/)
- [TypeScript Handbook](https://www.typescriptlang.org/docs/handbook/)
