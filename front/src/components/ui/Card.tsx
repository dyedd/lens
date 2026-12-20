import type * as React from "react";

import { cn } from "@/lib/classNames";

function Card({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card"
      className={cn(
        "flex flex-col gap-section overflow-hidden rounded-xl bg-muted/55 py-section text-sm text-card-foreground shadow-none",
        className,
      )}
      {...props}
    />
  );
}

function CardContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-content"
      className={cn("px-section", className)}
      {...props}
    />
  );
}

export { Card, CardContent };
