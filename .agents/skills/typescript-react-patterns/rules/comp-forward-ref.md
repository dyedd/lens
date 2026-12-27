---
title: Ref as a Prop (forwardRef)
impact: CRITICAL
impactDescription: "ensures ref types match actual DOM elements without forwardRef boilerplate"
tags: component, ref, ref-as-prop, forwardRef, react-19
---

## Ref as a Prop (forwardRef)

**Impact: CRITICAL (ensures ref types match actual DOM elements without forwardRef boilerplate)**

In React 19, function components receive `ref` as a regular prop, so new components no longer need `forwardRef`. Declare `ref` in the props type with the element (or handle) type it points to, and pass it straight to that element. `forwardRef` still works, but React has said it will be deprecated in a future release: keep it only in libraries that must also support React 18.

## Incorrect

```tsx
// ❌ Bad
// forwardRef boilerplate in a React 19 codebase
const Input = React.forwardRef<HTMLInputElement, InputProps>((props, ref) => {
  return <input ref={ref} {...props} />;
});
Input.displayName = 'Input';

// ref not declared in props - TypeScript rejects <Button ref={...}>
interface ButtonProps {
  variant: 'primary' | 'secondary';
}

function Button({ variant }: ButtonProps) {
  return <button>{variant}</button>;
}

// Wrong element type, silenced with a cast
function Card({ ref }: { ref?: React.Ref<HTMLDivElement> }) {
  return <section ref={ref as any} />;
}

// Generic component squeezed through forwardRef with a cast
const Select = forwardRef(SelectInner) as <T>(
  props: SelectProps<T> & { ref?: React.ForwardedRef<HTMLSelectElement> }
) => React.ReactElement;
```

**Problems:**
- `forwardRef` adds a wrapper, a separate render signature and a `displayName` chore that React 19 no longer needs
- A ref that is not in the props type is a compile error for callers
- A mismatched element type hides behind `as any` and breaks `ref.current` typing for the parent
- Generic components lose their type parameter through `forwardRef` and need a cast to get it back

## Correct

```tsx
// ✅ Good
import { useRef } from 'react';

// ref is just a prop: type it with React.Ref<Element>
interface InputProps extends Omit<React.ComponentPropsWithoutRef<'input'>, 'size'> {
  label: string;
  error?: string;
  size?: 'sm' | 'md' | 'lg';
  ref?: React.Ref<HTMLInputElement>;
}

function Input({ label, error, size = 'md', className, ref, ...rest }: InputProps) {
  return (
    <div className={`input-wrapper input-${size}`}>
      <label>{label}</label>
      <input
        ref={ref}
        className={`input ${error ? 'input-error' : ''} ${className ?? ''}`}
        aria-invalid={!!error}
        {...rest}
      />
      {error && <span className="error-message">{error}</span>}
    </div>
  );
}

// Shortcut: ComponentProps<'button'> already includes a correctly typed ref
type ButtonProps = React.ComponentProps<'button'> & {
  variant: 'primary' | 'secondary';
};

function Button({ variant, className, ...rest }: ButtonProps) {
  // rest.ref is React.Ref<HTMLButtonElement> | undefined and is spread through
  return <button className={`btn-${variant} ${className ?? ''}`} {...rest} />;
}

// Generic components keep their type parameter - no cast needed
interface SelectOption<T> {
  value: T;
  label: string;
}

interface SelectProps<T> {
  options: SelectOption<T>[];
  value?: T;
  onChange: (value: T) => void;
  placeholder?: string;
  ref?: React.Ref<HTMLSelectElement>;
}

function Select<T>({ options, value, onChange, placeholder, ref }: SelectProps<T>) {
  return (
    <select
      ref={ref}
      value={value === undefined ? '' : String(value)}
      onChange={(e) => {
        const selected = options.find((opt) => String(opt.value) === e.target.value);
        if (selected) onChange(selected.value);
      }}
    >
      {placeholder && <option value="">{placeholder}</option>}
      {options.map((option) => (
        <option key={String(option.value)} value={String(option.value)}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

// Parent: the ref type flows from the prop declaration
function SignupForm() {
  const emailRef = useRef<HTMLInputElement>(null);
  const planRef = useRef<HTMLSelectElement>(null);

  return (
    <form onSubmit={(e) => { e.preventDefault(); emailRef.current?.focus(); }}>
      <Input ref={emailRef} label="Email" type="email" />
      <Select
        ref={planRef}
        options={[{ value: 1, label: 'Basic' }, { value: 2, label: 'Pro' }]}
        onChange={(plan) => console.log(plan)} // plan: number
      />
      <Button variant="primary" type="submit">Sign up</Button>
    </form>
  );
}
```

### Libraries that still support React 18

```tsx
// forwardRef is still the only option when the same component must run on React 18
import { forwardRef } from 'react';

export const LegacyInput = forwardRef<HTMLInputElement, React.ComponentPropsWithoutRef<'input'>>(
  (props, ref) => <input ref={ref} {...props} />
);
LegacyInput.displayName = 'LegacyInput';
```

**Benefits:**
- No wrapper and no `displayName` chore: the component is a plain named function
- `React.Ref<HTMLInputElement>` accepts object refs and callback refs, and the parent's `useRef<HTMLInputElement>(null)` matches it
- Generic components keep full inference (`plan` is `number` above) without the `forwardRef` cast
- To expose custom methods instead of the DOM node, combine the `ref` prop with `useImperativeHandle` (see `ref-imperative-handle`)

Reference: [React 19: ref as a prop](https://react.dev/blog/2024/12/05/react-19#ref-as-a-prop), [forwardRef reference](https://react.dev/reference/react/forwardRef)
