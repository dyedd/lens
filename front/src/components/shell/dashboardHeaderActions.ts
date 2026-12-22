import {
  createContext,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

type DashboardHeaderActionsContextValue = {
  setActions: Dispatch<SetStateAction<ReactNode>>;
};

export const DashboardHeaderActionsContext =
  createContext<DashboardHeaderActionsContextValue | null>(null);

export function useDashboardHeaderActionsState() {
  const [actions, setActions] = useState<ReactNode>(null);
  const value = useMemo(() => ({ setActions }), []);

  return { actions, value };
}

export function DashboardHeaderActions({ children }: { children: ReactNode }) {
  const context = useContext(DashboardHeaderActionsContext);

  useEffect(() => {
    if (!context) {
      return;
    }

    context.setActions(children);
    return () => {
      context.setActions((current) => (current === children ? null : current));
    };
  }, [children, context]);

  return null;
}
