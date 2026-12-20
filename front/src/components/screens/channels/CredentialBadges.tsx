import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/Tooltip";
import type { Locale } from "./channelTypes";

type Props = {
  keys: Array<{ id: string; label: string }>;
  totalCount: number;
  details: string[];
  locale: Locale;
};

export function CredentialBadges({ keys, totalCount, details, locale }: Props) {
  if (!keys.length) {
    return <span className="text-xs text-muted-foreground">-</span>;
  }
  const coversAllKeys = totalCount > 1 && keys.length >= totalCount;
  const hiddenCount = keys.length - 2;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          aria-label={
            locale === "zh-CN" ? "查看模型来源" : "View model sources"
          }
          className="h-7 min-w-0 gap-relationship px-0 text-left font-normal hover:bg-transparent"
        >
          {coversAllKeys ? (
            <Badge variant="secondary">
              {locale === "zh-CN"
                ? `全部 ${totalCount} 个`
                : `All ${totalCount}`}
            </Badge>
          ) : (
            keys.slice(0, 2).map((key) => (
              <Badge
                key={key.id}
                variant="secondary"
                className="max-w-[60px] shrink px-control"
              >
                <span className="truncate">{key.label}</span>
              </Badge>
            ))
          )}
          {!coversAllKeys && hiddenCount > 0 ? (
            <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
              +{hiddenCount}
            </span>
          ) : null}
        </Button>
      </TooltipTrigger>
      <TooltipContent
        side="top"
        className="flex-col items-start gap-relationship"
      >
        {details.map((line) => (
          <span key={line}>{line}</span>
        ))}
      </TooltipContent>
    </Tooltip>
  );
}
