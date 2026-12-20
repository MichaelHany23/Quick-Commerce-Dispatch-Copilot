import { useState, type FormEvent } from "react";
import { usePrototype } from "../../app/PrototypeProvider";
import { COPILOT_SUGGESTIONS } from "../../app/prototype-options";
import { Icon } from "../../components/Icon";
import { formatCairoClock, shortId } from "../../lib/format";
import { ProposalCard } from "./ProposalCard";

export function CopilotPanel({ compact = false }: { compact?: boolean }) {
  const {
    copilotMessages,
    copilotProposal,
    submitCopilotMessage,
    confirmCopilotProposal,
    cancelCopilotProposal,
    planVersion,
    activeJob,
  } = usePrototype();
  const [input, setInput] = useState("");
  const [confirmError, setConfirmError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!input.trim()) return;
    submitCopilotMessage(input);
    setInput("");
    setConfirmError(null);
  };

  const handleSuggestion = (prompt: string) => {
    submitCopilotMessage(prompt);
    setConfirmError(null);
  };

  const handleConfirm = () => {
    const result = confirmCopilotProposal();
    setConfirmError(result.ok ? null : (result.error ?? "Confirmation failed."));
  };

  const handleCancel = () => {
    cancelCopilotProposal();
    setConfirmError(null);
  };

  return (
    <div className={`copilot-panel ${compact ? "copilot-panel--compact" : ""}`} data-testid="copilot-panel">
      <div className="copilot-context-bar">
        <span>
          <Icon name="shield" size={14} /> Preview context: plan v{planVersion}
        </span>
        {activeJob && (
          <span className={`job-chip job-chip--${activeJob.status}`} data-testid="copilot-job-status">
            Job {shortId(activeJob.job_id)} · {activeJob.status}
          </span>
        )}
      </div>

      <div className="copilot-messages" role="log" aria-live="polite" data-testid="copilot-messages">
        {copilotMessages.map((message) => (
          <div
            key={message.id}
            className={`chat-message chat-message--${message.role}`}
          >
            {message.role === "assistant" && (
              <span className="chat-avatar" aria-hidden="true">
                <Icon name="sparkles" size={15} />
              </span>
            )}
            <div className="chat-bubble">
              <p>{message.text}</p>
              <time dateTime={message.occurred_at}>{formatCairoClock(message.occurred_at)}</time>
            </div>
          </div>
        ))}
      </div>

      {copilotProposal && (
        <ProposalCard
          proposal={copilotProposal}
          error={confirmError}
          onConfirm={handleConfirm}
          onCancel={handleCancel}
        />
      )}

      <div className="copilot-suggestions" aria-label="Suggested instructions">
        {COPILOT_SUGGESTIONS.map((suggestion, index) => (
          <button
            key={suggestion}
            type="button"
            className="suggestion-chip"
            onClick={() => handleSuggestion(suggestion)}
            data-testid={`copilot-suggestion-${index}`}
          >
            {suggestion}
          </button>
        ))}
      </div>

      <form className="copilot-form" onSubmit={handleSubmit}>
        <label className="sr-only" htmlFor={compact ? "copilot-drawer-input" : "copilot-page-input"}>
          Ask the operations copilot
        </label>
        <textarea
          id={compact ? "copilot-drawer-input" : "copilot-page-input"}
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="Ask for a dispatch change, e.g. Mark Rider 2 unavailable for 30 minutes"
          rows={compact ? 2 : 3}
          data-testid="copilot-input"
        />
        <div className="copilot-form__footer">
          <span className="panel-footnote">
            The copilot proposes typed actions only — it never mutates live state.
          </span>
          <button
            type="submit"
            className="button button--primary"
            disabled={!input.trim()}
            data-testid="copilot-send"
          >
            <Icon name="sparkles" size={15} />
            Prepare proposal
          </button>
        </div>
      </form>
    </div>
  );
}
