---
title: FC vs Function Declaration
impact: CRITICAL
impactDescription: "ensures consistent and future-proof component typing"
tags: component, FC, function, declaration
---

## FC vs Function Declaration

**Impact: CRITICAL (ensures consistent and future-proof component typing)**

Choosing between `React.FC` and regular function declarations for component typing. In React 19 `React.FC<P>` is only a call signature, `(props: P) => ReactNode | Promise<ReactNode>`, plus `displayName`: it adds no `children`, no `defaultProps` and no `ref`. Typing the props parameter directly says the same thing with less ceremony and keeps generics simple, so prefer plain function declarations.

## Incorrect

```tsx
// ❌ Bad
import React, { FC } from 'react';

interface ButtonProps {
  label: string;
  onClick: () => void;
}

// FC adds nothing here: no children (removed from FC in @types/react 18),
// no defaultProps (removed for function components in React 19), no ref
const Button: FC<ButtonProps> = ({ label, onClick }) => {
  return <button onClick={onClick}>{label}</button>;
};

// FC makes it harder to use generics
const List: FC<{ items: string[] }> = ({ items }) => (
  <ul>
    {items.map((item) => (
      <li key={item}>{item}</li>
    ))}
  </ul>
);
```

**Problems:**
- `React.FC` makes generic components awkward to type: a `const` arrow typed as `FC<Props<T>>` cannot declare its own `<T>`
- Older articles promise implicit `children` or `defaultProps` support from `FC`; neither applies to React 19 types
- A `ref` prop (React 19) still has to be declared in the props type, so `FC` saves nothing there either

## Correct

```tsx
// ✅ Good
// Using regular function declarations with explicit return types
interface ButtonProps {
  label: string;
  onClick: () => void;
}

function Button({ label, onClick }: ButtonProps): React.ReactElement {
  return <button onClick={onClick}>{label}</button>;
}

// Arrow function with explicit typing
const Card = ({ title, children }: {
  title: string;
  children: React.ReactNode;
}): React.ReactElement => {
  return (
    <div className="card">
      <h2>{title}</h2>
      {children}
    </div>
  );
};

// Generic components are cleaner without FC
interface ListProps<T> {
  items: T[];
  renderItem: (item: T) => React.ReactNode;
}

function List<T>({ items, renderItem }: ListProps<T>): React.ReactElement {
  return <ul>{items.map(renderItem)}</ul>;
}

// Named function export for better debugging
interface User { id: string; name: string; email: string }

export function UserProfile({ user }: { user: User }): React.ReactElement {
  return <div>{user.name}</div>;
}
```

**Benefits:**
- Explicit over implicit: regular functions require explicit children prop declaration
- Generic support: regular functions work better with TypeScript generics
- Consistency: one style for plain, generic and ref-taking components (`ref` is just another prop in React 19)
- Better debugging: named function declarations appear with their names in DevTools
- `React.FC` is not wrong in React 19, only redundant; if a codebase already uses it, consistency matters more than rewriting it

Reference: [React + TypeScript](https://react.dev/learn/typescript), [React TypeScript Cheatsheet](https://react-typescript-cheatsheet.netlify.app)
