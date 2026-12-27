---
title: useActionState, useOptimistic and use Typing
impact: HIGH
impactDescription: "keeps React 19 Action state, optimistic values and suspended reads typed end to end"
tags: hook, useActionState, useOptimistic, use, actions, react-19
---

## useActionState, useOptimistic and use Typing

**Impact: HIGH (keeps React 19 Action state, optimistic values and suspended reads typed end to end)**

React 19 adds `useActionState` (state that is the result of an Action), `useOptimistic` (a temporary value shown while an Action runs) and `use` (read a promise or context during render). Their types are inferred from the function and initial value you pass, so the job is to type those inputs: annotate the action's `previousState` and payload, give the optimistic reducer typed parameters, and pass `use` a typed `Promise<T>` or `Context<T>`.

## Incorrect

```tsx
// ❌ Bad
import { use, useActionState, useOptimistic } from 'react';

// Untyped action: previousState and formData are implicitly any
// (an error under strict), so nothing about the form data is checked
const [error, submitAction, isPending] = useActionState(async (previousState, formData) => {
  const name = formData.get('name'); // formData: any
  return name ? null : 'Name is required';
}, null);

// Action returns a different shape than initialState
type SaveState = { error: string | null; savedAt: Date | null };
const [state, saveAction] = useActionState(
  async (previous: SaveState, formData: FormData) => {
    await saveProfile(formData);
    return { savedAt: new Date() }; // Error: Property 'error' is missing
  },
  { error: null, savedAt: null },
);

// Optimistic reducer without parameter types: newTodo is unknown,
// so the returned array no longer matches the todo type (compile error)
const [optimisticTodos, addOptimisticTodo] = useOptimistic(todos, (state, newTodo) => [...state, newTodo]);

// Promise created during render: a new promise every render, so use() suspends forever
function Comments({ postId }: { postId: string }) {
  const comments = use(fetchComments(postId));
  return <CommentList comments={comments} />;
}
```

**Problems:**
- Unannotated action parameters are implicit `any` (a `strict` error): the form data and previous state go unchecked
- The action's return type must match `initialState`; a missing field is a compile error, or worse, an `any` that hides it
- An untyped `useOptimistic` action parameter is `unknown`, so the reducer does not compile until it is typed
- `use` does not support promises created in render: pass a promise created outside render (by a loader, a parent, or a caching library)

## Correct

```tsx
// ✅ Good
import { Suspense, createContext, use, useActionState, useOptimistic, startTransition } from 'react';

// useActionState: annotate previousState and the payload; return the same type
type SaveState = { error: string | null; savedAt: Date | null };

const initialSaveState: SaveState = { error: null, savedAt: null };

async function saveProfileAction(previous: SaveState, formData: FormData): Promise<SaveState> {
  const name = formData.get('name');
  if (typeof name !== 'string' || name.trim() === '') {
    return { ...previous, error: 'Name is required' };
  }
  await saveProfile(formData);
  return { error: null, savedAt: new Date() };
}

function ProfileForm() {
  // state: SaveState, formAction: (payload: FormData) => void, isPending: boolean
  const [state, formAction, isPending] = useActionState(saveProfileAction, initialSaveState);

  return (
    <form action={formAction}>
      <input name="name" />
      <button type="submit" disabled={isPending}>Save</button>
      {state.error && <p role="alert">{state.error}</p>}
      {state.savedAt && <p>Saved at {state.savedAt.toLocaleTimeString()}</p>}
    </form>
  );
}

// Non-form payloads: type the payload and dispatch inside a transition
type CartAction = { type: 'add'; productId: string } | { type: 'remove'; productId: string };

function CartButtons({ productId }: { productId: string }) {
  const [count, dispatch, isPending] = useActionState(
    async (previous: number, action: CartAction) => {
      await updateCart(action);
      return action.type === 'add' ? previous + 1 : previous - 1;
    },
    0,
  );

  return (
    <button
      disabled={isPending}
      onClick={() => startTransition(() => dispatch({ type: 'add', productId }))}
    >
      Add ({count})
    </button>
  );
}

// useOptimistic: typed reducer; the update runs inside an Action
interface Todo {
  id: string;
  title: string;
  pending?: boolean;
}

function TodoList({ todos, addTodo }: { todos: Todo[]; addTodo: (title: string) => Promise<void> }) {
  const [optimisticTodos, addOptimisticTodo] = useOptimistic(
    todos,
    (state: Todo[], newTodo: Todo): Todo[] => [...state, newTodo],
  );

  async function createAction(formData: FormData) {
    const title = String(formData.get('title') ?? '');
    addOptimisticTodo({ id: crypto.randomUUID(), title, pending: true });
    await addTodo(title);
  }

  return (
    <form action={createAction}>
      <input name="title" />
      <ul>
        {optimisticTodos.map((todo) => (
          <li key={todo.id} style={{ opacity: todo.pending ? 0.5 : 1 }}>{todo.title}</li>
        ))}
      </ul>
    </form>
  );
}

// use(): pass a typed promise created outside render; T is inferred
interface Comment {
  id: string;
  body: string;
}

function Comments({ commentsPromise }: { commentsPromise: Promise<Comment[]> }) {
  const comments = use(commentsPromise); // Comment[]
  return <ul>{comments.map((c) => <li key={c.id}>{c.body}</li>)}</ul>;
}

function PostPage({ commentsPromise }: { commentsPromise: Promise<Comment[]> }) {
  return (
    <Suspense fallback={<p>Loading comments...</p>}>
      <Comments commentsPromise={commentsPromise} />
    </Suspense>
  );
}

// use() also reads context, and unlike useContext it may run after an early return
const ThemeContext = createContext<'light' | 'dark'>('light');

function Heading({ children }: { children?: React.ReactNode }) {
  if (children == null) return null;
  const theme = use(ThemeContext); // 'light' | 'dark'
  return <h1 className={`heading-${theme}`}>{children}</h1>;
}
```

**Benefits:**
- `useActionState(action, initialState)` infers `[state, dispatch, isPending]` from the annotated action, so `dispatch` only accepts the payload type
- Returning `Promise<SaveState>` makes TypeScript check every branch against the initial state
- A typed `useOptimistic` reducer means the optimistic list has the same type as the real one
- `use(promise)` returns the resolved type without a cast; `use(Context)` returns the context type
- Prefer inference over explicit type arguments; if you need them, `useActionState<State, Payload>` takes the state and payload types

Reference: [useActionState](https://react.dev/reference/react/useActionState), [useOptimistic](https://react.dev/reference/react/useOptimistic), [use](https://react.dev/reference/react/use), [React 19](https://react.dev/blog/2024/12/05/react-19)
