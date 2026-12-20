import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { Icon } from "../../components/Icon";
import { formatCairoClock, shortId } from "../../lib/format";
import { CopilotPanel } from "./CopilotPanel";

const GUARDRAILS = [
  {
    icon: "shield" as const,
    title: "Allowlisted typed actions only",
    detail: "The assistant can propose rider availability, order priority, or re-plan actions — never raw SQL or arbitrary code.",
  },
  {
    icon: "route" as const,
    title: "Dry-run before any write",
    detail: "Every state-changing proposal includes a before/after KPI and plan diff computed against an isolated snapshot.",
  },
  {
    icon: "check" as const,
    title: "Explicit dispatcher confirmation",
    detail: "Confirmation re-checks the current plan version, queues a re-plan, and records an audit trail. It never claims the solver already finished.",
  },
];

export function CopilotPage() {
  return (
    <PrototypeBoundary>
      <CopilotPageContent />
    </PrototypeBoundary>
  );
}

function CopilotPageContent() {
  const { audit, activeJob, planVersion } = usePrototype();
  const copilotAudit = audit.filter((entry) => entry.action.startsWith("copilot")).slice(0, 6);

  return (
    <div className="page" data-testid="copilot-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="sparkles" size={14} /> Dispatch intelligence
          </p>
          <h1 className="page-title">Operations Copilot</h1>
          <p className="page-subtitle">
            Turn plain-language requests into typed proposals with a dry-run preview and explicit confirmation.
          </p>
        </div>
        <span className="prototype-pill">Prototype · simulated reasoning</span>
      </header>

      <div className="two-column-grid copilot-layout">
        <section className="panel panel--flush">
          <CopilotPanel />
        </section>

        <aside className="stack">
          <section className="panel">
            <div className="panel-header">
              <div>
                <p className="eyebrow">Guardrails</p>
                <h2>How proposals stay safe</h2>
              </div>
            </div>
            <ul className="guardrail-list">
              {GUARDRAILS.map((item) => (
                <li key={item.title} className="guardrail-item">
                  <span className="guardrail-icon" aria-hidden="true">
                    <Icon name={item.icon} size={17} />
                  </span>
                  <div>
                    <strong>{item.title}</strong>
                    <p>{item.detail}</p>
                  </div>
                </li>
              ))}
            </ul>
          </section>

          <section className="panel">
            <div className="panel-header">
              <div>
                <p className="eyebrow">Worker state</p>
                <h2>Plan &amp; re-plan</h2>
              </div>
              <span className="badge badge--neutral">plan v{planVersion}</span>
            </div>
            <div className="panel-body">
              {activeJob ? (
                <div className="job-summary" data-testid="copilot-active-job">
                  <div className="job-summary__top">
                    <span className="mono">Job {shortId(activeJob.job_id)}</span>
                    <span className={`job-chip job-chip--${activeJob.status}`}>
                      {activeJob.status}
                    </span>
                  </div>
                  <p className="muted-copy">
                    Expected plan v{activeJob.expected_plan_version ?? "–"} · attempts{" "}
                    {activeJob.attempts}
                  </p>
                  <p className="panel-footnote">
                    Re-plan jobs progress queued → running → succeeded in this simulated
                    environment.
                  </p>
                </div>
              ) : (
                <p className="muted-copy">
                  No job queued yet. Confirm a proposal or trigger a re-plan from the overview.
                </p>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-header">
              <div>
                <p className="eyebrow">Audit trail</p>
                <h2>Copilot activity</h2>
              </div>
            </div>
            {copilotAudit.length === 0 ? (
              <p className="muted-copy">Confirmed or cancelled proposals will appear here.</p>
            ) : (
              <ul className="compact-list" data-testid="copilot-audit-list">
                {copilotAudit.map((entry) => (
                  <li key={entry.id} className="compact-list__item">
                    <div>
                      <strong>{entry.action.replaceAll("_", " ")}</strong>
                      <p>{entry.detail}</p>
                    </div>
                    <time dateTime={entry.occurredAt}>{formatCairoClock(entry.occurredAt)}</time>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
