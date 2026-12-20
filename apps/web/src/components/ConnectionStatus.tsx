import { usePrototype } from "../app/PrototypeProvider";
import type { MockScenario } from "../api/mock-adapter";

const STATUS_BY_SCENARIO: Record<
  MockScenario,
  { label: string; detail: string; tone: "success" | "warning" | "danger" | "info" }
> = {
  populated: { label: "Simulated live", detail: "stream + 5s fallback", tone: "success" },
  empty: { label: "Connected", detail: "no active records", tone: "info" },
  loading: { label: "Syncing", detail: "2000 ms mock delay", tone: "info" },
  no_plan: { label: "Connected", detail: "no published plan", tone: "info" },
  degraded: { label: "Degraded solver", detail: "timeout incumbent", tone: "warning" },
  stale: { label: "Stale data", detail: "polling fallback", tone: "warning" },
  error: { label: "Disconnected", detail: "mock API unavailable", tone: "danger" },
};

export function ConnectionStatus() {
  const { scenario } = usePrototype();
  const status = STATUS_BY_SCENARIO[scenario];

  return (
    <div
      className={`connection-status connection-status--${status.tone}`}
      data-testid="connection-status"
      title={`${status.label}: ${status.detail}`}
    >
      <span className="connection-status__dot" aria-hidden="true" />
      <span className="connection-status__copy">
        <span className="connection-status__label">{status.label}</span>
        <span className="connection-status__detail">{status.detail}</span>
      </span>
    </div>
  );
}
