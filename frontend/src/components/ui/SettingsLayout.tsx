import type { ComponentProps, ReactNode } from "react";
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/Field";
import { Separator } from "@/components/ui/Separator";
import { cn } from "@/lib/classNames";

export function SettingsPage({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      className={cn(
        "space-y-region pb-page md:space-y-region xl:space-y-page xl:pb-10",
        className,
      )}
      {...props}
    />
  );
}

export function SettingsSection({
  title,
  actions,
  children,
  className,
  headerClassName,
  ...props
}: Omit<ComponentProps<"section">, "title"> & {
  title?: ReactNode;
  actions?: ReactNode;
  headerClassName?: string;
}) {
  return (
    <section className={cn("space-y-field", className)} {...props}>
      {title || actions ? (
        <div
          className={cn(
            actions
              ? "flex min-h-9 items-center justify-between gap-control md:gap-field"
              : "flex min-h-9 items-center",
            headerClassName,
          )}
        >
          <div className="min-w-0">
            {title ? <h3 className="page-section-title">{title}</h3> : null}
          </div>
          {actions ? (
            <div className="flex shrink-0 items-center justify-end gap-control">
              {actions}
            </div>
          ) : null}
        </div>
      ) : null}
      <div className="rounded-xl border border-border/55 bg-card p-panel">
        {children}
      </div>
    </section>
  );
}

export function SettingsFieldRow({
  title,
  description,
  htmlFor,
  children,
  className,
  controlClassName,
  invalid = false,
}: {
  title: ReactNode;
  description?: ReactNode;
  htmlFor?: string;
  children: ReactNode;
  className?: string;
  controlClassName?: string;
  invalid?: boolean;
}) {
  return (
    <Field data-invalid={invalid} className={className}>
      <div className="flex flex-col gap-control md:flex-row md:items-start md:gap-section xl:gap-region">
        <div className="min-w-0 flex-1">
          <FieldLabel htmlFor={htmlFor}>{title}</FieldLabel>
          {description ? (
            <FieldDescription className="text-xs">
              {description}
            </FieldDescription>
          ) : null}
        </div>
        <div
          className={cn(
            "flex w-full min-w-0 flex-col justify-start gap-relationship md:w-44 md:shrink-0 md:items-end xl:w-52",
            controlClassName,
          )}
        >
          {children}
        </div>
      </div>
    </Field>
  );
}

export function SettingsFieldList({
  className,
  ...props
}: ComponentProps<typeof FieldGroup>) {
  return (
    <FieldGroup
      className={cn("gap-field md:gap-section", className)}
      {...props}
    />
  );
}

export function SettingsSectionSeparator({
  className,
  ...props
}: ComponentProps<typeof Separator>) {
  return (
    <Separator className={cn("my-panel bg-border/60", className)} {...props} />
  );
}
