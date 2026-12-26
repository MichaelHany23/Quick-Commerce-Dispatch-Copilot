import { usePrototype } from "../app/PrototypeProvider";
import type { MockScenario } from "../api/mock-adapter";
import { useOptionalI18n, type TranslationKey } from "../i18n";
import { en } from "../i18n/en";

const STATUS_BY_SCENARIO: Record<
  MockScenario,
  {
    labelKey: TranslationKey;
    detailKey: TranslationKey;
    tone: "success" | "warning" | "danger" | "info";
  }
> = {
  populated: {
    labelKey: "connection.populated.label",
    detailKey: "connection.populated.detail",
    tone: "success",
  },
  empty: {
    labelKey: "connection.empty.label",
    detailKey: "connection.empty.detail",
    tone: "info",
  },
  loading: {
    labelKey: "connection.loading.label",
    detailKey: "connection.loading.detail",
    tone: "info",
  },
  no_plan: {
    labelKey: "connection.noPlan.label",
    detailKey: "connection.noPlan.detail",
    tone: "info",
  },
  degraded: {
    labelKey: "connection.degraded.label",
    detailKey: "connection.degraded.detail",
    tone: "warning",
  },
  stale: {
    labelKey: "connection.stale.label",
    detailKey: "connection.stale.detail",
    tone: "warning",
  },
  error: {
    labelKey: "connection.error.label",
    detailKey: "connection.error.detail",
    tone: "danger",
  },
};

export interface ConnectionStatusProps {
  isLiveMode?: boolean;
}

export function ConnectionStatus({ isLiveMode = false }: ConnectionStatusProps = {}) {
  const { scenario } = usePrototype();
  const i18n = useOptionalI18n();
  const status = isLiveMode
    ? {
        labelKey: "connection.live.label" as const,
        detailKey: "connection.live.detail" as const,
        tone: "success" as const,
      }
    : STATUS_BY_SCENARIO[scenario];
  const label = i18n ? i18n.t(status.labelKey) : en[status.labelKey];
  const detail = i18n ? i18n.t(status.detailKey) : en[status.detailKey];

  return (
    <div
      className={`connection-status connection-status--${status.tone}`}
      data-testid="connection-status"
      title={`${label}: ${detail}`}
    >
      <span className="connection-status__dot" aria-hidden="true" />
      <span className="connection-status__copy">
        <span className="connection-status__label">{label}</span>
        <span className="connection-status__detail">{detail}</span>
      </span>
    </div>
  );
}
