import { ErrorState, Icon, LoadingSkeleton } from "../../components";
import { formatCairoDateTime } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";
import { useHealthProbes } from "./useHealth";

export function HealthPage() {
  const t = useLocalizedText();
  const {
    liveness,
    readiness,
    isLoading,
    isFetching,
    error,
    dataUpdatedAt,
    refresh,
  } = useHealthProbes();

  const isHealthy =
    liveness?.status === "ok" &&
    readiness?.status === "ready" &&
    readiness.database === "ok" &&
    readiness.worker_queue === "ok";

  const formatProbeStatus = (status: string | undefined) => {
    switch (status) {
      case "ok":
        return t("health.status.ok");
      case "ready":
        return t("health.status.ready");
      case "not_ready":
        return t("health.status.notReady");
      case "degraded":
        return t("health.status.degraded");
      default:
        return t("health.status.unavailable");
    }
  };

  return (
    <div className="page health-page" data-testid="health-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="activity" size={14} /> {t("health.eyebrow")}
          </p>
          <h1 className="page-title">{t("health.title")}</h1>
          <p className="page-subtitle">{t("health.subtitle")}</p>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={refresh}
            disabled={isFetching}
            data-testid="health-refresh"
          >
            <Icon name="refresh" size={15} />
            {t("health.refresh")}
          </button>
        </div>
      </header>

      {isLoading ? (
        <div className="panel panel-body" data-testid="health-loading">
          <LoadingSkeleton variant="card" count={2} />
        </div>
      ) : error && !liveness && !readiness ? (
        <ErrorState
          error={error instanceof Error ? error : "Health probes unavailable"}
          onRetry={refresh}
          testId="health-error"
        />
      ) : (
        <>
          <div
            className={`callout ${isHealthy ? "callout--info" : "callout--warning"}`}
            role={isHealthy ? "status" : "alert"}
            data-testid={isHealthy ? "health-status-ok" : "health-status-degraded"}
          >
            <Icon name={isHealthy ? "check" : "alert"} size={16} />
            <div>
              <strong>
                {isHealthy
                  ? t("health.healthyBanner.title")
                  : t("health.degradedBanner.title")}
              </strong>
              <p>
                {isHealthy
                  ? t("health.healthyBanner.body")
                  : t("health.degradedBanner.body")}
              </p>
            </div>
          </div>

          <div className="stat-strip" aria-label="Health probes">
            <div className="stat-tile" data-testid="health-liveness-tile">
              <span className="stat-tile__label">{t("health.liveness.label")}</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {formatProbeStatus(liveness?.status)}
              </strong>
            </div>
            <div className="stat-tile" data-testid="health-readiness-tile">
              <span className="stat-tile__label">{t("health.readiness.label")}</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {formatProbeStatus(readiness?.status)}
              </strong>
            </div>
            <div className="stat-tile" data-testid="health-db-tile">
              <span className="stat-tile__label">{t("health.database.label")}</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {formatProbeStatus(readiness?.database)}
              </strong>
            </div>
            <div className="stat-tile" data-testid="health-queue-tile">
              <span className="stat-tile__label">{t("health.workerQueue.label")}</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {formatProbeStatus(readiness?.worker_queue)}
              </strong>
            </div>
          </div>

          {dataUpdatedAt > 0 && (
            <p className="panel-footnote page-footnote">
              <Icon name="clock" size={13} />{" "}
              {t("health.checkedAt", {
                time: formatCairoDateTime(new Date(dataUpdatedAt).toISOString()),
              })}
            </p>
          )}
        </>
      )}
    </div>
  );
}
