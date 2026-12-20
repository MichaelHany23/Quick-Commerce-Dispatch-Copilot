interface LoadingStateProps {
  message?: string;
  size?: "sm" | "md" | "lg";
}

export function LoadingState({ message = "Loading...", size = "md" }: LoadingStateProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={message}
      className="loading-state"
      data-testid="loading-state"
    >
      <div className={`spinner spinner--${size}`} aria-hidden="true" />
      <span className="loading-state__message">{message}</span>
    </div>
  );
}

interface LoadingSkeletonProps {
  variant?: "text" | "card" | "table-row" | "kpi";
  count?: number;
  className?: string;
}

export function LoadingSkeleton({
  variant = "text",
  count = 1,
  className = "",
}: LoadingSkeletonProps) {
  const skeletons = Array.from({ length: count }, (_, index) => (
    <div key={index} className={`skeleton-block skeleton-block--${variant}`}>
      {variant === "kpi" && (
        <>
          <div className="skeleton-line skeleton-line--short" />
          <div className="skeleton-line skeleton-line--value" />
        </>
      )}
      {variant === "card" && (
        <>
          <div className="skeleton-line skeleton-line--medium" />
          <div className="skeleton-line skeleton-line--half" />
          <div className="skeleton-line" />
        </>
      )}
      {variant === "table-row" && (
        <div className="skeleton-row">
          <div className="skeleton-line skeleton-line--xs" />
          <div className="skeleton-line skeleton-line--sm" />
          <div className="skeleton-line skeleton-line--xs" />
          <div className="skeleton-line skeleton-line--sm" />
        </div>
      )}
      {variant === "text" && <div className="skeleton-line" />}
    </div>
  ));

  return (
    <div className={`skeleton-stack ${className}`} data-testid="loading-skeleton" aria-hidden="true">
      {skeletons}
    </div>
  );
}
