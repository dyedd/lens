import type * as React from "react";

import { cn } from "@/lib/classNames";

export function SidebarGroup({
  className,
  ...props
}: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="sidebar-group"
      data-sidebar="group"
      className={cn(
        "relative flex w-full min-w-0 flex-col p-control",
        className,
      )}
      {...props}
    />
  );
}
