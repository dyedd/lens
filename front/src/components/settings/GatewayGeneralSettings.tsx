import { Field, FieldError, FieldLabel } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import {
  SettingsFieldList,
  SettingsFieldRow,
} from "@/components/ui/SettingsLayout";
import { Switch } from "@/components/ui/Switch";
import { Textarea } from "@/components/ui/Textarea";
import { type Locale, titleForLocale } from "@/lib/I18nContext";

type GatewayGeneralSettingsProps = {
  locale: Locale;
  proxyUrl: string;
  corsAllowOrigins: string;
  authAccessTokenMinutes: string;
  firstTokenTimeoutSeconds: string;
  streamIdleTimeoutSeconds: string;
  maxRequestBodyBytes: string;
  authAccessTokenMinutesError?: string;
  firstTokenTimeoutSecondsError?: string;
  streamIdleTimeoutSecondsError?: string;
  maxRequestBodyBytesError?: string;
  isRelayLogBodyEnabled: boolean;
  onProxyUrlChange: (value: string) => void;
  onCorsAllowOriginsChange: (value: string) => void;
  onAuthAccessTokenMinutesChange: (value: string) => void;
  onFirstTokenTimeoutSecondsChange: (value: string) => void;
  onStreamIdleTimeoutSecondsChange: (value: string) => void;
  onMaxRequestBodyBytesChange: (value: string) => void;
  onRelayLogBodyEnabledChange: (checked: boolean) => void;
};

export function GatewayGeneralSettings({
  locale,
  proxyUrl,
  corsAllowOrigins,
  authAccessTokenMinutes,
  firstTokenTimeoutSeconds,
  streamIdleTimeoutSeconds,
  maxRequestBodyBytes,
  authAccessTokenMinutesError,
  firstTokenTimeoutSecondsError,
  streamIdleTimeoutSecondsError,
  maxRequestBodyBytesError,
  isRelayLogBodyEnabled,
  onProxyUrlChange,
  onCorsAllowOriginsChange,
  onAuthAccessTokenMinutesChange,
  onFirstTokenTimeoutSecondsChange,
  onStreamIdleTimeoutSecondsChange,
  onMaxRequestBodyBytesChange,
  onRelayLogBodyEnabledChange,
}: GatewayGeneralSettingsProps) {
  return (
    <SettingsFieldList>
      <SettingsFieldRow
        title={titleForLocale(locale, "上游代理", "Upstream proxy")}
      >
        <Input
          className="w-full"
          value={proxyUrl}
          onChange={(event) => onProxyUrlChange(event.target.value)}
          placeholder="http://127.0.0.1:7890"
        />
      </SettingsFieldRow>
      <Field>
        <FieldLabel>
          {titleForLocale(
            locale,
            "跨域资源共享 (CORS) 允许源",
            "Allowed CORS Origins",
          )}
        </FieldLabel>
        <Textarea
          className="mt-control min-h-[92px]"
          value={corsAllowOrigins}
          onChange={(event) => onCorsAllowOriginsChange(event.target.value)}
          placeholder={"*\nhttp://localhost:3000"}
        />
      </Field>
      <SettingsFieldRow
        htmlFor="gateway-auth-access-token-minutes"
        title={titleForLocale(
          locale,
          "管理员登录有效期（分钟）",
          "Admin session lifetime (minutes)",
        )}
        invalid={Boolean(authAccessTokenMinutesError)}
      >
        <Input
          id="gateway-auth-access-token-minutes"
          className="w-full"
          type="number"
          required
          min="1"
          max="525600"
          step="1"
          value={authAccessTokenMinutes}
          aria-invalid={Boolean(authAccessTokenMinutesError)}
          onChange={(event) =>
            onAuthAccessTokenMinutesChange(event.target.value)
          }
        />
        {authAccessTokenMinutesError ? (
          <FieldError>{authAccessTokenMinutesError}</FieldError>
        ) : null}
      </SettingsFieldRow>
      <SettingsFieldRow
        htmlFor="gateway-first-token-timeout-seconds"
        title={titleForLocale(
          locale,
          "首个 Token 超时（秒）",
          "First token timeout (seconds)",
        )}
        invalid={Boolean(firstTokenTimeoutSecondsError)}
      >
        <Input
          id="gateway-first-token-timeout-seconds"
          className="w-full"
          type="number"
          required
          min="0"
          max="86400"
          step="any"
          value={firstTokenTimeoutSeconds}
          aria-invalid={Boolean(firstTokenTimeoutSecondsError)}
          onChange={(event) =>
            onFirstTokenTimeoutSecondsChange(event.target.value)
          }
        />
        {firstTokenTimeoutSecondsError ? (
          <FieldError>{firstTokenTimeoutSecondsError}</FieldError>
        ) : null}
      </SettingsFieldRow>
      <SettingsFieldRow
        htmlFor="gateway-stream-idle-timeout-seconds"
        title={titleForLocale(
          locale,
          "流式响应空闲超时（秒）",
          "Stream idle timeout (seconds)",
        )}
        invalid={Boolean(streamIdleTimeoutSecondsError)}
      >
        <Input
          id="gateway-stream-idle-timeout-seconds"
          className="w-full"
          type="number"
          required
          min="0"
          max="86400"
          step="any"
          value={streamIdleTimeoutSeconds}
          aria-invalid={Boolean(streamIdleTimeoutSecondsError)}
          onChange={(event) =>
            onStreamIdleTimeoutSecondsChange(event.target.value)
          }
        />
        {streamIdleTimeoutSecondsError ? (
          <FieldError>{streamIdleTimeoutSecondsError}</FieldError>
        ) : null}
      </SettingsFieldRow>
      <SettingsFieldRow
        htmlFor="gateway-max-request-body-bytes"
        title={titleForLocale(
          locale,
          "请求体大小上限（字节）",
          "Request body limit (bytes)",
        )}
        invalid={Boolean(maxRequestBodyBytesError)}
      >
        <Input
          id="gateway-max-request-body-bytes"
          className="w-full"
          type="number"
          required
          min="0"
          step="1"
          value={maxRequestBodyBytes}
          aria-invalid={Boolean(maxRequestBodyBytesError)}
          onChange={(event) => onMaxRequestBodyBytesChange(event.target.value)}
        />
        {maxRequestBodyBytesError ? (
          <FieldError>{maxRequestBodyBytesError}</FieldError>
        ) : null}
      </SettingsFieldRow>
      <SettingsFieldRow
        htmlFor="gateway-log-bodies"
        title={titleForLocale(
          locale,
          "记录请求和响应正文",
          "Log request and response bodies",
        )}
        description={titleForLocale(
          locale,
          "关闭后，日志仍保留隐私规则命中的原文。",
          "Even when off, logs retain the original text matched by privacy rules.",
        )}
      >
        <Switch
          id="gateway-log-bodies"
          checked={isRelayLogBodyEnabled}
          onCheckedChange={onRelayLogBodyEnabledChange}
        />
      </SettingsFieldRow>
    </SettingsFieldList>
  );
}
