import type { ForeignSiteFormat } from "@/lib/api/foreignImports";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

const FOREIGN_SITE_FORMAT_LABELS: Record<ForeignSiteFormat, [string, string]> =
  {
    lens: ["Lens 备份", "Lens backup"],
    metapi: ["Metapi", "Metapi"],
    sub2api: ["Sub2API", "Sub2API"],
    ccload: ["ccLoad", "ccLoad"],
    all_api_hub: ["All API Hub", "All API Hub"],
    octopus: ["Octopus", "Octopus"],
    cli_proxy_api: ["CLIProxyAPI", "CLIProxyAPI"],
  };

export function foreignSiteFormatLabel(
  format: ForeignSiteFormat,
  locale: Locale,
): string {
  const [zh, en] = FOREIGN_SITE_FORMAT_LABELS[format];
  return titleForLocale(locale, zh, en);
}
