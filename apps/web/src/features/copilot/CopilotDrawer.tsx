import { useEffect } from "react";
import { Icon } from "../../components/Icon";
import { CopilotPanel } from "./CopilotPanel";

export function CopilotDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose, open]);

  if (!open) return null;

  return (
    <div
      className="drawer-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <aside className="copilot-drawer" role="dialog" aria-modal="true" aria-label="Operations copilot">
        <header className="copilot-drawer__header">
          <div className="copilot-drawer__identity">
            <span className="avatar avatar--accent" aria-hidden="true">
              <Icon name="sparkles" size={17} />
            </span>
            <div>
              <p className="eyebrow">Guardrailed assistant</p>
              <h2>Operations Copilot</h2>
            </div>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Close copilot"
            data-testid="copilot-close-button"
          >
            <Icon name="close" size={18} />
          </button>
        </header>
        <div className="copilot-drawer__body">
          <CopilotPanel compact />
        </div>
      </aside>
    </div>
  );
}
