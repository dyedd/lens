---
title: useImperativeHandle Typing
impact: HIGH
impactDescription: "enables type-safe parent-to-child method calls via refs"
tags: refs, useImperativeHandle, ref-as-prop, expose-methods
---

## useImperativeHandle Typing

**Impact: HIGH (enables type-safe parent-to-child method calls via refs)**

`useImperativeHandle` lets a child component expose specific methods to a parent via a ref. Define a handle interface for the exposed methods and, in React 19, declare `ref?: React.Ref<Handle>` as a regular prop and pass it to `useImperativeHandle`. No `forwardRef` is needed (keep `forwardRef<Handle, Props>` only for libraries that must also run on React 18).

## Incorrect

```tsx
// ❌ Bad
// No handle type — parent has no idea what methods are available
function Timer({ ref }: { ref?: React.Ref<any> }) {
  const [count, setCount] = useState(0);

  useImperativeHandle(ref, () => ({
    start() { /* ... */ },
    stop() { /* ... */ },
    reset() { /* ... */ },
  }));

  return <div>{count}</div>;
}

// Parent — useRef(null) gives RefObject<null>: ref.current is never, no autocomplete
function Parent() {
  const timerRef = useRef(null);

  const handleClick = () => {
    // Error: Property 'start' does not exist on type 'never'
    timerRef.current?.start();
  };

  return <Timer ref={timerRef} />;
}
```

**Problems:**
- `ref` is untyped — parent gets no autocomplete or type checking on exposed methods
- `useRef(null)` without a type gives `RefObject<null>`, so every call on `ref.current` is an error; typing it `any` instead lets typos like `stat()` through
- No contract between parent and child about what the ref exposes

## Correct

```tsx
// ✅ Good
// 1. Define the handle type — this is the ref's public API
interface TimerHandle {
  start: () => void;
  stop: () => void;
  reset: () => void;
  getCount: () => number;
}

// 2. Declare ref as a prop typed with the handle (React 19: no forwardRef)
interface TimerProps {
  interval?: number;
  ref?: React.Ref<TimerHandle>;
}

function Timer({ interval = 1000, ref }: TimerProps) {
  const [count, setCount] = useState(0);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // 3. useImperativeHandle exposes only these methods
  useImperativeHandle(ref, () => ({
    start() {
      if (intervalRef.current) return;
      intervalRef.current = setInterval(() => {
        setCount((c) => c + 1);
      }, interval);
    },
    stop() {
      if (intervalRef.current) {
        clearInterval(intervalRef.current);
        intervalRef.current = null;
      }
    },
    reset() {
      setCount(0);
    },
    getCount() {
      return count;
    },
  }), [interval, count]);

  return <div>Count: {count}</div>;
}

// 4. Parent uses the handle type for full type safety
function Dashboard() {
  const timerRef = useRef<TimerHandle>(null);

  const handleStart = () => {
    timerRef.current?.start(); // Autocomplete shows start, stop, reset, getCount
  };

  const handleStop = () => {
    timerRef.current?.stop();
  };

  const handleReset = () => {
    timerRef.current?.reset();
  };

  const showCount = () => {
    const count = timerRef.current?.getCount();
    console.log("Current count:", count); // count is number | undefined
  };

  return (
    <div>
      <Timer ref={timerRef} interval={500} />
      <button onClick={handleStart}>Start</button>
      <button onClick={handleStop}>Stop</button>
      <button onClick={handleReset}>Reset</button>
      <button onClick={showCount}>Log Count</button>
    </div>
  );
}
```

**Benefits:**
- `TimerHandle` interface creates a clear contract for the ref's public API
- `ref?: React.Ref<TimerHandle>` in the props makes the ref type flow to the parent, and `useImperativeHandle` checks the returned object against `TimerHandle`
- A plain named function: no `forwardRef` wrapper or `displayName` (React 19)
- Parent gets full autocomplete and type checking on `timerRef.current`
- Only explicitly exposed methods are accessible — internal state stays encapsulated

Reference: [useImperativeHandle](https://react.dev/reference/react/useImperativeHandle), [React 19: ref as a prop](https://react.dev/blog/2024/12/05/react-19#ref-as-a-prop)
