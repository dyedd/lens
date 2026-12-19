import type { ComponentType } from "react";
import { Link } from "react-router";
import { cn } from "@/lib/classNames";

export type OverviewStatDetail = {
  label: string;
  value: string;
  href?: string;
};

export type OverviewStatView = {
  icon: ComponentType<{ className?: string }>;
  title: string;
  value: string;
  details?: OverviewStatDetail[];
  detailsColumns?: 2;
};

type Props = {
  view: OverviewStatView;
};

export function OverviewStatCard({ view }: Props) {
  const Icon = view.icon;

  return (
    <div className="flex h-full w-full min-w-0 flex-col justify-between rounded-xl bg-muted/55 px-section py-section transition-colors hover:bg-muted/75 sm:px-panel">
      <div className="flex items-center justify-between gap-control text-xs text-muted-foreground">
        <span className="truncate font-medium">{view.title}</span>
        <Icon className="size-3.5 shrink-0 text-foreground/45" />
      </div>
      <p className="mt-control truncate text-base font-semibold tracking-tight tabular-nums text-card-foreground md:text-lg">
        {view.value}
      </p>
      {view.details?.length ? (
        <dl
          className={cn(
            "mt-field grid grid-cols-1 gap-x-section gap-y-relationship pt-relationship text-xs",
            view.detailsColumns === 2 && "grid-cols-2",
          )}
        >
          {view.details.map((detail) => (
            <div
              key={detail.label}
              className="flex min-w-0 items-baseline justify-between gap-control"
            >
              <dt className="truncate text-muted-foreground">{detail.label}</dt>
              <dd className="shrink-0 font-medium tabular-nums text-foreground">
                {detail.href ? (
                  <Link
                    className="underline decoration-dotted underline-offset-4 hover:text-primary"
                    to={detail.href}
                    aria-label={`${detail.label} ${detail.value}`}
                  >
                    {detail.value}
                  </Link>
                ) : (
                  detail.value
                )}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </div>
  );
}
