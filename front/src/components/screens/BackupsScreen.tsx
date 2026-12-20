import { ConfigExportCard } from "@/components/settings/config-transfer/ConfigExportCard";
import { ConfigImportCard } from "@/components/settings/config-transfer/ConfigImportCard";
import { ForeignImportCard } from "@/components/settings/config-transfer/ForeignImportCard";
import {
  SettingsPage,
  SettingsSectionSeparator,
} from "@/components/ui/SettingsLayout";
import { useI18n } from "@/lib/I18nContext";

export function BackupsScreen() {
  const { locale } = useI18n();
  return (
    <SettingsPage>
      <ConfigExportCard locale={locale} />
      <SettingsSectionSeparator />
      <ConfigImportCard locale={locale} />
      <SettingsSectionSeparator />
      <ForeignImportCard locale={locale} />
    </SettingsPage>
  );
}
