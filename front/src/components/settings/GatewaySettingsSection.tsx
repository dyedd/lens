import { HeaderRows } from "@/components/ruleEditors/HeaderRows";
import { ParamRuleRows } from "@/components/ruleEditors/ParamRuleRows";
import { TabsContent } from "@/components/ui/Tabs";
import { type Locale, titleForLocale } from "@/lib/I18nContext";
import { GatewayGeneralSettings } from "./GatewayGeneralSettings";
import { SettingsSectionCard } from "./SettingsSectionCard";
import type { useSettingsDraft } from "./useSettingsDraft";

type SettingsDraftController = ReturnType<typeof useSettingsDraft>;

export function GatewaySettingsSection({
  locale,
  settings,
}: {
  locale: Locale;
  settings: SettingsDraftController;
}) {
  const { draft } = settings;

  return (
    <TabsContent value="gateway" className="mt-0">
      <SettingsSectionCard title={titleForLocale(locale, "网关", "Gateway")}>
        <div className="space-y-page">
          <GatewayGeneralSettings
            locale={locale}
            proxyUrl={draft.proxyUrl}
            corsAllowOrigins={draft.corsAllowOrigins}
            authAccessTokenMinutes={draft.authAccessTokenMinutes}
            firstTokenTimeoutSeconds={draft.firstTokenTimeoutSeconds}
            streamIdleTimeoutSeconds={draft.streamIdleTimeoutSeconds}
            maxRequestBodyBytes={draft.maxRequestBodyBytes}
            authAccessTokenMinutesError={
              settings.numericSettingErrors.authAccessTokenMinutes
            }
            firstTokenTimeoutSecondsError={
              settings.numericSettingErrors.firstTokenTimeoutSeconds
            }
            streamIdleTimeoutSecondsError={
              settings.numericSettingErrors.streamIdleTimeoutSeconds
            }
            maxRequestBodyBytesError={
              settings.numericSettingErrors.maxRequestBodyBytes
            }
            isRelayLogBodyEnabled={draft.isRelayLogBodyEnabled}
            onProxyUrlChange={(value) =>
              settings.setDraftValue("proxyUrl", value)
            }
            onCorsAllowOriginsChange={(value) =>
              settings.setDraftValue("corsAllowOrigins", value)
            }
            onAuthAccessTokenMinutesChange={(value) =>
              settings.setDraftValue("authAccessTokenMinutes", value)
            }
            onFirstTokenTimeoutSecondsChange={(value) =>
              settings.setDraftValue("firstTokenTimeoutSeconds", value)
            }
            onStreamIdleTimeoutSecondsChange={(value) =>
              settings.setDraftValue("streamIdleTimeoutSeconds", value)
            }
            onMaxRequestBodyBytesChange={(value) =>
              settings.setDraftValue("maxRequestBodyBytes", value)
            }
            onRelayLogBodyEnabledChange={(isEnabled) =>
              settings.setDraftValue("isRelayLogBodyEnabled", isEnabled)
            }
          />
          <HeaderRows
            title={titleForLocale(locale, "全局请求头", "Global headers")}
            headers={draft.upstreamHeadersConfig.rules}
            locale={locale}
            onAdd={settings.addGlobalHeader}
            onUpdate={settings.updateGlobalHeader}
            onRemove={settings.removeGlobalHeader}
          />
          <ParamRuleRows
            title={titleForLocale(
              locale,
              "全局参数规则",
              "Global parameter rules",
            )}
            locale={locale}
            rules={draft.upstreamParamOverrideConfig.rules}
            onChange={(rules) =>
              settings.setDraftValue("upstreamParamOverrideConfig", { rules })
            }
          />
        </div>
      </SettingsSectionCard>
    </TabsContent>
  );
}
