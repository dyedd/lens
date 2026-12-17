import { Badge } from "@/components/ui/Badge";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/Tooltip";
import type { RequestLogItem } from "@/lib/api/requests";
import { cn } from "@/lib/classNames";
import { titleForLocale } from "@/lib/I18nContext";
import { formatErrorSummary } from "./requestView";

export function RequestOutcomeBadge({
  status,
  statusCode,
  locale,
  errorMessage,
  privacyStatus,
  isStream,
}: {
  status: RequestLogItem["lifecycle_status"];
  statusCode: number | null | undefined;
  locale: "zh-CN" | "en-US";
  errorMessage?: string | null;
  privacyStatus: RequestLogItem["privacy_status"];
  isStream?: boolean;
}) {
  const labelMap: Record<RequestLogItem["lifecycle_status"], [string, string]> =
    {
      connecting: ["连接中", "Connecting"],
      streaming: ["响应中", "Streaming"],
      succeeded: ["成功", "Success"],
      failed: ["失败", "Failed"],
      cancelled: ["已取消", "Cancelled"],
    };
  const label =
    privacyStatus === "blocked"
      ? titleForLocale(locale, "隐私已拦截", "Privacy blocked")
      : titleForLocale(locale, ...labelMap[status]);
  const isActive = status === "connecting" || status === "streaming";
  const isFailure = status === "failed" || privacyStatus === "blocked";
  const variant = isFailure ? "destructive" : "secondary";

  const reason =
    status === "failed"
      ? [
          statusCode === null || statusCode === undefined
            ? null
            : `HTTP ${statusCode}`,
          formatErrorSummary(errorMessage),
        ]
          .filter(Boolean)
          .join("\n")
      : "";

  const badge = (
    <Badge
      variant={variant}
      tabIndex={reason ? 0 : undefined}
      className={cn(
        "h-5 gap-control bg-muted/50 px-control text-xs font-normal",
        isActive &&
          "bg-primary/5 text-primary dark:bg-primary/20 dark:text-chart-1",
        isFailure && "bg-card",
        status === "succeeded" && !isFailure && "text-foreground/85",
        status === "cancelled" && !isFailure && "text-muted-foreground",
      )}
    >
      {isActive ? (
        <span
          className="size-1.5 shrink-0 animate-pulse rounded-full bg-current"
          aria-hidden="true"
        />
      ) : null}
      <span>{label}</span>
      {status === "succeeded" &&
      privacyStatus !== "blocked" &&
      isStream !== undefined ? (
        <span>
          ·{" "}
          {isStream
            ? titleForLocale(locale, "流式", "Stream")
            : titleForLocale(locale, "非流式", "Non-stream")}
        </span>
      ) : null}
      {status === "failed" && statusCode != null ? (
        <span className="font-mono tabular-nums">· {statusCode}</span>
      ) : null}
    </Badge>
  );
  if (!reason) return badge;

  return (
    <Tooltip>
      <TooltipTrigger asChild>{badge}</TooltipTrigger>
      <TooltipContent className="max-w-sm whitespace-pre-wrap" side="bottom">
        {reason}
      </TooltipContent>
    </Tooltip>
  );
}
