import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/Select";
import { type Locale, titleForLocale } from "@/lib/I18nContext";
import type { HeaderRuleDraft } from "@/lib/upstreamRules";

export type HeaderRowsProps = {
  title: string;
  headers: HeaderRuleDraft[];
  locale: Locale;
  onAdd: () => void;
  onUpdate: (index: number, patch: Partial<HeaderRuleDraft>) => void;
  onRemove: (index: number) => void;
};

export function HeaderRows({
  title,
  headers,
  locale,
  onAdd,
  onUpdate,
  onRemove,
}: HeaderRowsProps) {
  return (
    <div className="space-y-control">
      <div className="flex h-9 items-center justify-between gap-field">
        <h4 className="text-sm font-semibold">{title}</h4>
        <Button
          type="button"
          variant="ghost"
          size="default"
          className="gap-control px-control text-sm text-muted-foreground shadow-none"
          onClick={onAdd}
        >
          <Plus className="size-3.5" />
          {titleForLocale(locale, "添加请求头", "Add header")}
        </Button>
      </div>
      {headers.length ? (
        <div className="space-y-field sm:space-y-control">
          {headers.map((header, index) => (
            <div
              key={index}
              className="grid grid-cols-[minmax(0,1fr)_6.75rem_auto] items-center gap-control sm:flex"
            >
              <Input
                className="col-span-full min-w-0 sm:flex-1"
                value={header.key}
                onChange={(event) =>
                  onUpdate(index, { key: event.target.value })
                }
                placeholder="X-Header-Name"
                aria-label={titleForLocale(locale, "请求头名称", "Header key")}
              />
              <Input
                className="min-w-0 sm:flex-1"
                value={header.value}
                disabled={header.action === "remove"}
                onChange={(event) =>
                  onUpdate(index, { value: event.target.value })
                }
                placeholder="value"
                aria-label={titleForLocale(locale, "请求头值", "Header value")}
              />
              <Select
                value={header.action}
                onValueChange={(value) =>
                  onUpdate(index, {
                    action: value as HeaderRuleDraft["action"],
                  })
                }
              >
                <SelectTrigger
                  className="h-8 w-full shrink-0 sm:w-[6.75rem]"
                  aria-label={titleForLocale(
                    locale,
                    "请求头动作",
                    "Header action",
                  )}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="override">
                    {titleForLocale(locale, "覆盖", "Override")}
                  </SelectItem>
                  <SelectItem value="append">
                    {titleForLocale(locale, "追加", "Append")}
                  </SelectItem>
                  <SelectItem value="remove">
                    {titleForLocale(locale, "删除", "Remove")}
                  </SelectItem>
                </SelectContent>
              </Select>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="shrink-0 text-muted-foreground shadow-none"
                aria-label={titleForLocale(
                  locale,
                  "删除请求头",
                  "Remove header",
                )}
                onClick={() => onRemove(index)}
              >
                <Trash2 className="size-3.5" />
              </Button>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
