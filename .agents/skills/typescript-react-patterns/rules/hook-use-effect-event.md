---
title: useEffectEvent Typing
impact: MEDIUM
impactDescription: "reads the latest props and state in an Effect without re-running it"
tags: hook, useEffectEvent, useEffect, dependencies, react-19-2
---

## useEffectEvent Typing

**Impact: MEDIUM (reads the latest props and state in an Effect without re-running it)**

`useEffectEvent` (React 19.2) splits the "event" part of an Effect out of the Effect, so it always sees the latest props and state without being a dependency. Its type is the type of the callback you pass (`useEffectEvent<T extends Function>(callback: T): T`), so annotate the callback's parameters and return type. Call the result only from inside Effects or other Effect Events, never during render, and never put it in a dependency array.

## Incorrect

```tsx
// ❌ Bad
import { useEffect, useEffectEvent } from 'react';

function ChatRoom({ roomId, theme }: { roomId: string; theme: Theme }) {
  // Untyped parameter: message is implicitly any
  const onMessage = useEffectEvent((message) => {
    showToast(message.text, theme);
  });

  useEffect(() => {
    const connection = createConnection(roomId);
    connection.on('message', onMessage);
    connection.connect();
    return () => connection.disconnect();
  }, [roomId, onMessage]); // Effect Events are not dependencies

  // Called during render, or passed to a child
  onMessage({ id: 'x', text: 'hello' });
  return <MessageList onMessage={onMessage} />;
}

// Used only to silence the dependency linter: roomId really is reactive
function Room({ roomId }: { roomId: string }) {
  const connect = useEffectEvent(() => createConnection(roomId).connect());
  useEffect(() => {
    connect();
  }, []); // the room never reconnects when roomId changes
  return null;
}
```

**Problems:**
- An untyped callback parameter is implicit `any`, and that `any` flows to every caller
- Effect Events do not have a stable identity, so listing one as a dependency re-runs the Effect every render
- Calling it during render or passing it to other components or Hooks is not allowed (the linter flags it)
- Wrapping reactive logic to dodge the dependency array hides real bugs: `roomId` must stay a dependency

## Correct

```tsx
// ✅ Good
import { useEffect, useEffectEvent } from 'react';

type Theme = 'light' | 'dark';

interface ChatMessage {
  id: string;
  text: string;
}

function ChatRoom({ roomId, theme }: { roomId: string; theme: Theme }) {
  // Typed callback: onMessage is (message: ChatMessage) => void
  const onMessage = useEffectEvent((message: ChatMessage): void => {
    showToast(message.text, theme); // always the latest theme
  });

  useEffect(() => {
    const connection = createConnection(roomId);
    connection.on('message', (message) => onMessage(message));
    connection.connect();
    return () => connection.disconnect();
  }, [roomId]); // ✅ All dependencies declared (Effect Events aren't dependencies)

  return <h1>Welcome to {roomId}</h1>;
}

// Effect Event that reads the latest state from a timer
function AutoSave({ draft, onSave }: { draft: string; onSave: (text: string) => Promise<void> }) {
  const saveLatest = useEffectEvent(async (): Promise<void> => {
    await onSave(draft);
  });

  useEffect(() => {
    const id = setInterval(() => {
      void saveLatest();
    }, 30_000);
    return () => clearInterval(id);
  }, []); // the interval is not reset on every keystroke

  return null;
}
```

**Benefits:**
- The returned function has exactly the callback's signature, so parameter and return types are checked at the call site in the Effect
- Effects re-run only for the values they really depend on (`roomId`), not for values only the event reads (`theme`)
- Replaces hand-written "latest ref" patterns (`useRef` + assign in an Effect) for this case
- Needs React 19.2+, @types/react 19.2+, and an up-to-date `eslint-plugin-react-hooks` so the linter knows not to ask for Effect Events as dependencies

Reference: [useEffectEvent](https://react.dev/reference/react/useEffectEvent), [React 19.2](https://react.dev/blog/2025/10/01/react-19-2#use-effect-event)
