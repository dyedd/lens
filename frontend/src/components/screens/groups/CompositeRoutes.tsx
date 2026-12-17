import { ArrowDown, ArrowUp, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Combobox, ComboboxOption } from "@/components/ui/Combobox";
import { Input } from "@/components/ui/Input";
import { Switch } from "@/components/ui/Switch";
import { TruncatedTooltip } from "@/components/ui/Tooltip";
import type {
  ModelGroup,
  ModelGroupCandidateItem,
  RouteEntry,
} from "@/lib/api/groups";

function identity(entry: RouteEntry) {
  return entry.kind === "group"
    ? entry.group_id
    : JSON.stringify([entry.channel_id, entry.credential_id, entry.model_name]);
}

export function CompositeRoutes({
  entries,
  groups,
  candidates,
  locale,
  onChange,
}: {
  entries: RouteEntry[];
  groups: ModelGroup[];
  candidates: ModelGroupCandidateItem[];
  locale: "zh-CN" | "en-US";
  onChange: (entries: RouteEntry[]) => void;
}) {
  const zh = locale === "zh-CN";
  const choices = new Map<string, { entry: RouteEntry; label: string }>();
  for (const group of groups)
    choices.set(group.id, {
      entry: { kind: "group", group_id: group.id, enabled: true },
      label: group.name,
    });
  for (const candidate of candidates) {
    for (const item of candidate.items) {
      const entry: RouteEntry = {
        kind: "model",
        channel_id: item.channel_id,
        credential_id: item.credential_id,
        model_name: item.model_name,
        enabled: true,
      };
      choices.set(identity(entry), {
        entry,
        label: [
          item.model_name,
          candidate.channel_name,
          candidate.credential_name || candidate.credential_mask,
          item.protocol,
        ].join(" · "),
      });
    }
  }
  const selected = new Set(entries.map(identity));
  function move(index: number, offset: number) {
    const next = entries.slice();
    next.splice(index + offset, 0, ...next.splice(index, 1));
    onChange(next);
  }
  function update(index: number, entry: RouteEntry) {
    onChange(
      entries.map((current, position) =>
        position === index ? entry : current,
      ),
    );
  }
  return (
    <section className="space-y-3">
      <div className="grid grid-cols-2 gap-3">
        {(["group", "model"] as const).map((kind) => {
          const title =
            kind === "group"
              ? zh
                ? "添加模型组"
                : "Add group"
              : zh
                ? "添加单模型"
                : "Add model";
          return (
            <Combobox
              key={kind}
              aria-label={title}
              className="w-full"
              value=""
              onValueChange={(key) => {
                const choice = choices.get(key);
                if (choice) onChange([...entries, choice.entry]);
              }}
            >
              <ComboboxOption value="" disabled>
                {title}
              </ComboboxOption>
              {Array.from(choices, ([key, choice]) =>
                choice.entry.kind === kind && !selected.has(key) ? (
                  <ComboboxOption key={key} value={key}>
                    {choice.label}
                  </ComboboxOption>
                ) : null,
              )}
            </Combobox>
          );
        })}
      </div>
      <ol className="divide-y rounded-lg border bg-card">
        {entries.map((entry, index) => {
          const key = identity(entry);
          const label =
            choices.get(key)?.label ??
            (entry.kind === "group" ? entry.group_id : entry.model_name);
          return (
            <li
              key={key}
              className="flex flex-wrap items-center gap-2 px-3 py-2"
            >
              <span className="text-xs tabular-nums text-muted-foreground">
                {index + 1}
              </span>
              <Switch
                size="sm"
                aria-label={label}
                checked={entry.enabled}
                onCheckedChange={(enabled) =>
                  update(index, { ...entry, enabled })
                }
              />
              <TruncatedTooltip content={label}>
                <span className="min-w-24 flex-1 truncate text-sm">
                  {label}
                  {!choices.has(key) && (zh ? "（不可用）" : " (unavailable)")}
                </span>
              </TruncatedTooltip>
              <Input
                className="h-8 w-32 text-xs"
                aria-label={zh ? "计价模型" : "Billing model"}
                placeholder={zh ? "计价模型（可选）" : "Billing model"}
                value={entry.billing_model_name ?? ""}
                onChange={(event) =>
                  update(index, {
                    ...entry,
                    billing_model_name: event.target.value || null,
                  })
                }
              />
              <div className="flex">
                <Button
                  size="xs"
                  variant="ghost"
                  type="button"
                  aria-label={zh ? "上移" : "Move up"}
                  disabled={!index}
                  onClick={() => move(index, -1)}
                >
                  <ArrowUp />
                </Button>
                <Button
                  size="xs"
                  variant="ghost"
                  type="button"
                  aria-label={zh ? "下移" : "Move down"}
                  disabled={index === entries.length - 1}
                  onClick={() => move(index, 1)}
                >
                  <ArrowDown />
                </Button>
                <Button
                  size="xs"
                  variant="ghost"
                  type="button"
                  aria-label={zh ? "移除" : "Remove"}
                  onClick={() =>
                    onChange(entries.filter((item) => item !== entry))
                  }
                >
                  <Trash2 />
                </Button>
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
