import { Icon } from "../../components/Icon";

export function NotFoundPage() {
  return (
    <div className="page not-found-page" data-testid="not-found-page">
      <div className="panel not-found-card">
        <span className="not-found-code">404</span>
        <h1 className="page-title">Page not found</h1>
        <p className="page-subtitle">
          This route is not part of the DispatchIQ control-room prototype.
        </p>
        <a href="/overview" className="button button--primary">
          <Icon name="overview" size={15} />
          Back to overview
        </a>
      </div>
    </div>
  );
}
