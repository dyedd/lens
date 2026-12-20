import { Plus } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/Button";

type Props = {
  title: string;
  addLabel: string;
  onAdd: () => void;
  children: ReactNode;
};

export function RuleListSection({ title, addLabel, onAdd, children }: Props) {
  return (
    <div className="space-y-control">
      <div className="flex h-9 items-center justify-between gap-field">
        <h4 className="text-sm font-semibold">{title}</h4>
        <Button
          type="button"
          variant="ghost"
          size="default"
          className="gap-control px-control text-sm text-muted-foreground shadow-none"
          onClick={onAdd}
        >
          <Plus className="size-3.5" />
          {addLabel}
        </Button>
      </div>
      {children}
    </div>
  );
}
