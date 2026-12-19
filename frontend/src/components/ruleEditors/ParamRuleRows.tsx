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
import type { ParamOverrideRuleDraft } from "@/lib/upstreamRules";

type Props = {
  title: string;
  rules: ParamOverrideRuleDraft[];
  locale: Locale;
  onChange: (rules: ParamOverrideRuleDraft[]) => void;
};

const EMPTY_RULE: ParamOverrideRuleDraft = {
  path: "",
  action: "set",
  value: "",
};

export function ParamRuleRows({ title, rules, locale, onChange }: Props) {
  function updateRule(index: number, patch: Partial<ParamOverrideRuleDraft>) {
    onChange(
      rules.map((rule, currentIndex) =>
        currentIndex === index ? { ...rule, ...patch } : rule,
      ),
    );
  }

  function removeRule(index: number) {
    const nextRules = rules.filter((_, currentIndex) => currentIndex !== index);
    onChange(nextRules.length ? nextRules : [{ ...EMPTY_RULE }]);
  }

  return (
    <div className="space-y-control">
      <div className="flex h-9 items-center justify-between gap-field">
        <h4 className="text-sm font-semibold">{title}</h4>
        <Button
          type="button"
          variant="ghost"
          size="default"
          className="gap-control px-control text-sm text-muted-foreground shadow-none"
          onClick={() => onChange([...rules, { ...EMPTY_RULE }])}
        >
          <Plus className="size-3.5" />
          {titleForLocale(locale, "添加参数", "Add parameter")}
        </Button>
      </div>
      {rules.length ? (
        <div className="space-y-field sm:space-y-control">
          {rules.map((rule, index) => (
            <div
              key={index}
              className="grid grid-cols-[6.75rem_minmax(0,1fr)_auto] items-center gap-control sm:flex"
            >
              <Input
                className="col-span-full min-w-0 sm:flex-1"
                value={rule.path}
                onChange={(event) =>
                  updateRule(index, { path: event.target.value })
                }
                placeholder="metadata.trace"
                aria-label={titleForLocale(locale, "路径", "Path")}
              />
              <Select
                value={rule.action}
                onValueChange={(value) =>
                  updateRule(index, {
                    action: value as ParamOverrideRuleDraft["action"],
                  })
                }
              >
                <SelectTrigger
                  className="h-8 w-full shrink-0 sm:w-[6.75rem]"
                  aria-label={titleForLocale(locale, "动作", "Action")}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="set">
                    {titleForLocale(locale, "设置", "Set")}
                  </SelectItem>
                  <SelectItem value="delete">
                    {titleForLocale(locale, "删除", "Delete")}
                  </SelectItem>
                </SelectContent>
              </Select>
              <Input
                className="min-w-0 sm:flex-1"
                disabled={rule.action === "delete"}
                value={rule.value}
                onChange={(event) =>
                  updateRule(index, { value: event.target.value })
                }
                placeholder="true"
                aria-label={titleForLocale(locale, "JSON 值", "JSON value")}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="shrink-0 text-muted-foreground shadow-none"
                aria-label={titleForLocale(locale, "删除规则", "Remove rule")}
                onClick={() => removeRule(index)}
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
