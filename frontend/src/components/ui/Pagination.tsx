import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react";
import type * as React from "react";
import { Button } from "@/components/ui/Button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/DropdownMenu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/Tooltip";
import { cn } from "@/lib/classNames";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

export const PAGE_SIZE_OPTIONS = [25, 50, 100] as const;

type TablePaginationProps = {
  total: number;
  page: number;
  pageCount: number;
  pageSize: number;
  pageSizeOptions?: readonly number[];
  showPageSize?: boolean;
  summary?: React.ReactNode;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
  loading?: boolean;
  className?: string;
  locale: Locale;
};

export function TablePagination({
  total,
  page,
  pageCount,
  pageSize,
  pageSizeOptions = PAGE_SIZE_OPTIONS,
  showPageSize = true,
  summary,
  onPageChange,
  onPageSizeChange,
  loading = false,
  className,
  locale,
}: TablePaginationProps) {
  const normalizedPageCount = Math.max(1, pageCount);
  const currentPage = Math.min(Math.max(1, page), normalizedPageCount);
  const pageSizeLabel = (size: number) =>
    titleForLocale(locale, `${size} 条 / 页`, `${size} / page`);

  return (
    <div
      className={cn(
        "flex flex-wrap items-center justify-between gap-control px-relationship text-xs font-normal text-muted-foreground",
        className,
      )}
    >
      <p>
        {summary ??
          titleForLocale(
            locale,
            `共 ${total} 条，第 ${currentPage} / ${normalizedPageCount} 页`,
            `${total} items, page ${currentPage} / ${normalizedPageCount}`,
          )}
      </p>
      <div className="flex flex-wrap items-center gap-control">
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className="h-5 w-5 text-muted-foreground shadow-none hover:bg-muted hover:text-foreground"
              onClick={() => onPageChange(Math.max(1, page - 1))}
              disabled={loading || page <= 1}
              aria-label={titleForLocale(locale, "上一页", "Previous page")}
            >
              <ChevronLeftIcon className="size-4 stroke-1" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>
            {titleForLocale(locale, "上一页", "Previous page")}
          </TooltipContent>
        </Tooltip>
        {showPageSize ? (
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-5 px-control text-xs font-normal text-muted-foreground shadow-none hover:bg-muted hover:text-foreground"
                disabled={loading}
              >
                <span>{pageSizeLabel(pageSize)}</span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              className="w-[88px] min-w-[88px] space-y-relationship p-relationship"
            >
              {pageSizeOptions.map((value) => (
                <DropdownMenuItem
                  key={value}
                  disabled={loading}
                  onSelect={() => onPageSizeChange(value)}
                  className={cn(
                    "h-6 justify-end px-control py-0 text-xs font-normal text-muted-foreground focus:bg-muted focus:text-foreground",
                    value === pageSize && "bg-accent text-foreground",
                  )}
                >
                  <span className="inline-flex w-full items-center justify-end tabular-nums">
                    <span>{pageSizeLabel(value)}</span>
                  </span>
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className="h-5 w-5 text-muted-foreground shadow-none hover:bg-muted hover:text-foreground"
              onClick={() =>
                onPageChange(Math.min(normalizedPageCount, page + 1))
              }
              disabled={loading || page >= normalizedPageCount}
              aria-label={titleForLocale(locale, "下一页", "Next page")}
            >
              <ChevronRightIcon className="size-4 stroke-1" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>
            {titleForLocale(locale, "下一页", "Next page")}
          </TooltipContent>
        </Tooltip>
      </div>
    </div>
  );
}
