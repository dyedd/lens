import { ArrowDownUp, Check } from "lucide-react";
import { Button } from "@/components/ui/Button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/DropdownMenu";
import { cn } from "@/lib/classNames";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

type SortOption<T extends string> = {
  value: T;
  label: string;
};

type Props<T extends string> = {
  locale: Locale;
  value: T;
  options: readonly SortOption<T>[];
  onChange: (value: T) => void;
  contentClassName?: string;
};

export function SortMenu<T extends string>({
  locale,
  value,
  options,
  onChange,
  contentClassName,
}: Props<T>) {
  const label = titleForLocale(locale, "排序", "Sort");
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={label}
          className="h-8 px-control text-[13px] font-medium text-muted-foreground hover:text-foreground"
        >
          <ArrowDownUp className="size-3.5" />
          <span>
            {options.find((option) => option.value === value)?.label ?? label}
          </span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className={cn("w-40 p-control", contentClassName)}
      >
        {options.map((option) => (
          <DropdownMenuItem
            key={option.value}
            className="h-7 gap-control px-control py-0 text-xs"
            onSelect={() => onChange(option.value)}
          >
            <span className="flex-1 truncate">{option.label}</span>
            {value === option.value ? (
              <Check className="size-3.5 text-muted-foreground" />
            ) : null}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
