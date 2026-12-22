import { RotateCcw } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { TruncatedTooltip } from "@/components/ui/Tooltip";
import type { FoldedMember } from "./groupTypes";
import { formatMemberIdentity } from "./modelGroupFormatting";

interface ModelGroupExcludedMembersProps {
  locale: "zh-CN" | "en-US";
  excludedMembers: FoldedMember[];
  restoreExcludedMember: (foldKey: string) => void;
}

export function ModelGroupExcludedMembers({
  locale,
  excludedMembers,
  restoreExcludedMember,
}: ModelGroupExcludedMembersProps) {
  if (!excludedMembers.length) return null;
  const isZh = locale === "zh-CN";

  return (
    <section
      className="flex shrink-0 flex-col gap-field"
      aria-label={isZh ? "已排除" : "Excluded"}
    >
      <div className="flex items-center gap-control">
        <h4 className="text-sm font-semibold text-card-foreground">
          {isZh ? "未满足条件的成员" : "Filtered-out members"}
        </h4>
        <Badge variant="secondary" className="tabular-nums">
          {excludedMembers.length}
        </Badge>
      </div>
      <ul className="flex flex-col divide-y divide-border/50">
        {excludedMembers.map((member) => {
          const identity = formatMemberIdentity(member.subItems, locale);
          return (
            <li
              key={member.key}
              className="group/item flex min-w-0 items-center gap-control px-relationship py-control"
            >
              <div className="min-w-0 flex-1">
                <div className="truncate font-mono text-[13px] text-foreground">
                  {member.model_name}
                </div>
                <TruncatedTooltip
                  content={identity}
                  contentClassName="max-w-sm break-all"
                >
                  <div className="truncate text-xs text-muted-foreground">
                    {identity}
                  </div>
                </TruncatedTooltip>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="intent-reveal"
                onClick={() => restoreExcludedMember(member.key)}
              >
                <RotateCcw data-icon="inline-start" />
                {isZh ? "恢复" : "Restore"}
              </Button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
