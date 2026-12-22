import { Search, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { cn } from "@/lib/classNames";

const TOOLBAR_SEARCH_FORM_ID = "lens-toolbar-search-unbound";

export function ToolbarSearchInput({
  value,
  onChange,
  onClear,
  placeholder,
  clearLabel,
  className,
}: {
  value: string;
  onChange: (value: string) => void;
  onClear: () => void;
  placeholder: string;
  clearLabel: string;
  className?: string;
}) {
  return (
    <div
      data-toolbar-search=""
      className={cn("relative w-full max-w-sm", className)}
    >
      <Search className="pointer-events-none absolute top-1/2 left-field size-3.5 -translate-y-1/2 stroke-1 text-muted-foreground" />
      <Input
        type="search"
        // Detach from ancestor forms so Enter cannot trigger channel/group submit.
        form={TOOLBAR_SEARCH_FORM_ID}
        value={value}
        aria-label={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          if (event.nativeEvent.isComposing || event.keyCode === 229) return;
          event.preventDefault();
          event.stopPropagation();
        }}
        placeholder={placeholder}
        autoComplete="off"
        enterKeyHint="search"
        className={cn(
          "h-8 pl-9 [&::-webkit-search-cancel-button]:hidden [&::-webkit-search-decoration]:hidden",
          value ? "pr-9" : "pr-field",
        )}
      />
      {value ? (
        <Button
          type="button"
          variant="ghost"
          size="icon-xs"
          className="absolute top-1/2 right-relationship -translate-y-1/2 rounded-full"
          aria-label={clearLabel}
          onClick={onClear}
        >
          <X />
        </Button>
      ) : null}
    </div>
  );
}
