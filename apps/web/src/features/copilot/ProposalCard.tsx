import type { CopilotProposal } from "../../app/prototype-types";
import { Icon } from "../../components/Icon";
import { formatCairoTime, shortId } from "../../lib/format";
import { PlanDiff } from "./PlanDiff";

interface ProposalCardProps {
  proposal: CopilotProposal;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}

const STATUS_LABELS: Record<CopilotProposal["status"], string> = {
  pending: "Awaiting confirmation",
  confirmed: "Confirmed · queued",
  cancelled: "Cancelled",
  expired: "Expired",
  stale: "Stale plan version",
};

export function ProposalCard({ proposal, error, onConfirm, onCancel }: ProposalCardProps) {
  const statusTone =
    proposal.status === "pending"
      ? "warning"
      : proposal.status === "confirmed"
        ? "success"
        : proposal.status === "cancelled"
          ? "neutral"
          : "danger";

  return (
    <article className="proposal-card" data-testid="copilot-proposal-card">
      <header className="proposal-card__header">
        <div>
          <p className="eyebrow">
            <Icon name="sparkles" size={13} /> Typed proposal
          </p>
          <h3 className="proposal-card__title">{proposal.title}</h3>
        </div>
        <span className={`badge badge--${statusTone}`} data-testid="copilot-proposal-status">
          {STATUS_LABELS[proposal.status]}
        </span>
      </header>

      <p className="proposal-card__summary">{proposal.summary}</p>

      <div className="proposal-meta">
        <span>
          <Icon name="shield" size={13} /> Previewed against plan v{proposal.plan_version}
        </span>
        <span>
          <Icon name="clock" size={13} /> Preview expires {formatCairoTime(proposal.expires_at)} EET
        </span>
        <span>
          <Icon name="check" size={13} /> Requires confirmation
        </span>
      </div>

      <div className="typed-action">
        <p className="eyebrow">Allowlisted action payload</p>
        <pre>{JSON.stringify(proposal.action, null, 2)}</pre>
      </div>

      <PlanDiff preview={proposal.preview} />

      {proposal.conflict_message && (
        <div
          className={`inline-error ${proposal.status === "stale" ? "" : ""}`}
          role="alert"
          data-testid="copilot-conflict"
        >
          <Icon name="alert" size={16} />
          <span>{proposal.conflict_message}</span>
        </div>
      )}
      {error && (
        <div className="inline-error" role="alert" data-testid="copilot-confirm-error">
          <Icon name="alert" size={16} />
          <span>{error}</span>
        </div>
      )}

      {proposal.status === "confirmed" ? (
        <div className="proposal-outcome proposal-outcome--success" data-testid="copilot-outcome">
          <Icon name="check" size={16} />
          <div>
            <strong>Accepted — job {shortId(proposal.outcome_job_id ?? "job")} queued</strong>
            <p>
              The plan is not updated until the simulated worker publishes the next version.
            </p>
          </div>
        </div>
      ) : proposal.status === "cancelled" ? (
        <div className="proposal-outcome" data-testid="copilot-outcome">
          <Icon name="x" size={16} />
          <div>
            <strong>Proposal cancelled</strong>
            <p>No live state was changed and no job was queued.</p>
          </div>
        </div>
      ) : proposal.status === "pending" ? (
        <div className="proposal-actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={onCancel}
            data-testid="copilot-cancel-button"
          >
            <Icon name="x" size={15} />
            Cancel
          </button>
          <button
            type="button"
            className="button button--primary"
            onClick={onConfirm}
            data-testid="copilot-confirm-button"
          >
            <Icon name="check" size={15} />
            Confirm &amp; queue re-plan
          </button>
        </div>
      ) : null}
    </article>
  );
}
