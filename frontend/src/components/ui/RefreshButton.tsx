import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/classNames";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

type Props = {
  locale: Locale;
  loading: boolean;
  onRefresh: () => void;
};

export function RefreshButton({ locale, loading, onRefresh }: Props) {
  const label = titleForLocale(locale, "刷新", "Refresh");
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="text-muted-foreground hover:text-foreground"
      onClick={onRefresh}
      disabled={loading}
      aria-label={label}
    >
      <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
      {label}
    </Button>
  );
}
