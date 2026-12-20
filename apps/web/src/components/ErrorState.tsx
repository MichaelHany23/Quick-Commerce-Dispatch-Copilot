import type { ProblemDetails } from "../api/types";
import { Icon } from "./Icon";

interface ErrorStateProps {
  error: Error | ProblemDetails | string | null;
  onRetry?: () => void;
  retryLabel?: string;
  className?: string;
  testId?: string;
}

export function ErrorState({
  error,
  onRetry,
  retryLabel = "Try again",
  className = "",
  testId = "error-state",
}: ErrorStateProps) {
  if (!error) return null;

  let message: string;
  let code: string | undefined;
  let status: number | undefined;

  if (typeof error === "string") {
    message = error;
  } else if (error instanceof Error) {
    message = error.message;
  } else {
    message = error.detail;
    code = error.code;
    status = error.status;
  }

  return (
    <div role="alert" className={`error-state ${className}`} data-testid={testId}>
      <div className="error-state__icon" aria-hidden="true">
        <Icon name="alert" size={24} />
      </div>
      <div className="error-state__copy">
        <h3 className="error-state__title">Something went wrong</h3>
        <p className="error-state__message">{message}</p>
        {code && (
          <p className="error-state__meta">
            Code: {code}
            {status ? ` · Status: ${status}` : ""}
          </p>
        )}
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="button button--primary button--sm"
          data-testid="error-retry-button"
        >
          <Icon name="refresh" size={15} />
          {retryLabel}
        </button>
      )}
    </div>
  );
}

interface InlineErrorProps {
  message: string;
  className?: string;
}

export function InlineError({ message, className = "" }: InlineErrorProps) {
  return (
    <div role="alert" className={`inline-error ${className}`} data-testid="inline-error">
      <Icon name="alert" size={16} />
      <span>{message}</span>
    </div>
  );
}
