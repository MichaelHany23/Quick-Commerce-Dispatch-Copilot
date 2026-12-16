interface LoadingStateProps {
  message?: string;
  size?: "sm" | "md" | "lg";
}

export function LoadingState({ message = "Loading...", size = "md" }: LoadingStateProps) {
  const sizeClasses = {
    sm: "w-4 h-4 border-2",
    md: "w-8 h-8 border-3",
    lg: "w-12 h-12 border-4",
  };

  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={message}
      className="flex flex-col items-center justify-center gap-3 p-6"
      data-testid="loading-state"
    >
      <div
        className={`${sizeClasses[size]} border-current/30 rounded-full border-t-primary animate-spin`}
        aria-hidden="true"
      />
      <span className="text-sm text-muted-foreground">{message}</span>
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
  const skeletons = Array.from({ length: count }, (_, i) => (
    <div key={i} className={skeletonVariantClasses[variant]}>
      {variant === "kpi" && (
        <>
          <div className="h-4 w-3/4 rounded mb-2 bg-muted animate-pulse" />
          <div className="h-8 w-1/2 rounded bg-muted animate-pulse" />
        </>
      )}
      {variant === "card" && (
        <>
          <div className="h-4 w-3/4 rounded mb-2 bg-muted animate-pulse" />
          <div className="h-4 w-1/2 rounded bg-muted animate-pulse" />
          <div className="h-4 w-full rounded bg-muted animate-pulse" />
        </>
      )}
      {variant === "table-row" && (
        <div className="flex gap-4">
          <div className="h-4 w-24 rounded bg-muted animate-pulse" />
          <div className="h-4 w-32 rounded bg-muted animate-pulse" />
          <div className="h-4 w-20 rounded bg-muted animate-pulse" />
          <div className="h-4 w-24 rounded bg-muted animate-pulse" />
        </div>
      )}
      {variant === "text" && (
        <div className="h-4 w-full rounded bg-muted animate-pulse" />
      )}
    </div>
  ));

  return (
    <div className={`space-y-3 ${className}`} data-testid="loading-skeleton" aria-hidden="true">
      {skeletons}
    </div>
  );
}

const skeletonVariantClasses: Record<string, string> = {
  text: "",
  card: "p-4",
  "table-row": "px-4 py-3",
  kpi: "p-4",
};