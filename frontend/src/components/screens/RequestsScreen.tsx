import { ArrowUp } from "lucide-react";
import { useRef } from "react";
import { Button } from "@/components/ui/Button";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/Tooltip";
import { titleForLocale } from "@/lib/I18nContext";
import { RequestLogDetailSheet } from "./requests/RequestLogDetailSheet";
import { RequestsOverview } from "./requests/RequestsOverview";
import { useRequestsScreen } from "./requests/useRequestsScreen";

export function RequestsScreen() {
  const screen = useRequestsScreen();
  const detailTrigger = useRef<HTMLButtonElement | null>(null);
  const selectedItem =
    screen.logsQuery.data?.items.find((item) => item.id === screen.detailId) ??
    screen.detailQuery.data ??
    null;
  return (
    <TooltipProvider>
      <RequestsOverview
        locale={screen.locale}
        items={screen.logsQuery.data?.items ?? []}
        loading={screen.logsQuery.isLoading}
        fetching={screen.logsQuery.isFetching}
        keyword={screen.keyword}
        statusFilter={screen.statusFilter}
        protocolFilter={screen.protocolFilter}
        privacyFilter={screen.privacyFilter}
        period={screen.period}
        model={screen.model}
        agent={screen.agent}
        channelFilter={screen.channelFilter}
        channelOptions={screen.channelOptions}
        selectedGatewayKeyId={screen.selectedGatewayKeyId}
        gatewayKeyOptions={screen.gatewayKeyOptions}
        showGatewayKeyFilter={
          Boolean(screen.logsQuery.data?.gateway_has_multiple_keys) ||
          screen.gatewayKeyId !== null
        }
        modelPrefixOptions={screen.modelPrefixOptions}
        effectiveModelPrefix={screen.effectiveModelPrefix}
        sortMode={screen.sortMode}
        activeFilterCount={screen.activeFilterCount}
        clearingLogs={screen.clearingLogs}
        timeZone={screen.timeZone}
        page={screen.page}
        pageSize={screen.pageSize}
        total={screen.total}
        totalPages={screen.totalPages}
        onKeywordChange={(value) =>
          screen.updateFilter(() => screen.setKeyword(value))
        }
        onStatusChange={screen.setStatusFilter}
        onProtocolChange={(value) =>
          screen.updateFilter(() => screen.setProtocolFilter(value))
        }
        onPrivacyChange={(value) =>
          screen.updateFilter(() => screen.setPrivacyFilter(value))
        }
        onPeriodChange={screen.setPeriod}
        onAgentChange={screen.setAgent}
        onClearModel={screen.clearModel}
        onChannelChange={screen.setChannelFilter}
        onGatewayKeyChange={(value) =>
          screen.updateFilter(() => screen.setSelectedGatewayKeyId(value))
        }
        onModelPrefixChange={(value) =>
          screen.updateFilter(() => screen.setSelectedModelPrefix(value))
        }
        onSortChange={(value) =>
          screen.updateFilter(() => screen.setSortMode(value))
        }
        onReset={screen.resetFilters}
        onFiltersOpenChange={screen.setFiltersOpen}
        onRefresh={() => void screen.refreshLogs()}
        onClear={() => void screen.clearRequestLogs()}
        onPageChange={screen.setPage}
        onPageSizeChange={screen.changePageSize}
        onOpenDetail={(id, trigger) => {
          detailTrigger.current = trigger;
          screen.setDetailId(id);
        }}
        onCancel={(id) => screen.cancelRequest.mutate(id)}
        cancellingId={
          screen.cancelRequest.isPending
            ? screen.cancelRequest.variables
            : undefined
        }
        onCancelSelected={(ids) => {
          for (const id of ids) screen.cancelRequest.mutate(id);
        }}
        onDeleteSelected={(ids) => screen.deleteSelectedRequestLogs.mutate(ids)}
      />
      <RequestLogDetailSheet
        item={selectedItem}
        detail={screen.detailQuery.data}
        loading={screen.detailQuery.isLoading}
        error={screen.detailQuery.error}
        locale={screen.locale}
        timeZone={screen.timeZone}
        relayLogBodyEnabled={screen.relayLogBodyEnabled}
        onClose={() => screen.setDetailId(null)}
        onCloseAutoFocus={(event) => {
          if (!detailTrigger.current?.isConnected) return;
          event.preventDefault();
          detailTrigger.current.focus({ preventScroll: true });
        }}
        onCancel={(id) => screen.cancelRequest.mutate(id)}
        isCancelling={
          screen.cancelRequest.isPending &&
          screen.cancelRequest.variables === screen.detailId
        }
      />
      {screen.showBackToTop ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              id="requests-back-to-top"
              type="button"
              variant="outline"
              size="icon-lg"
              aria-label={titleForLocale(
                screen.locale,
                "返回顶部",
                "Back to top",
              )}
              className="fixed right-section bottom-section z-40 rounded-full sm:right-region sm:bottom-region"
              onClick={screen.scrollBackToTop}
            >
              <ArrowUp />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="left">
            {titleForLocale(screen.locale, "返回顶部", "Back to top")}
          </TooltipContent>
        </Tooltip>
      ) : null}
    </TooltipProvider>
  );
}
