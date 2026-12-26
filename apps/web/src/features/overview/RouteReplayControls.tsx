import { useEffect, useMemo, useRef, useState } from "react";
import type { AssignmentDTO, UUID } from "../../api/types";
import { formatCairoTime, shortId } from "../../lib/format";
import { buildReplaySteps } from "./overviewModel";
import { useLocalizedText } from "./useLocalizedText";

export interface RouteReplayControlsProps {
  assignments: readonly AssignmentDTO[];
  onStepOrder?: (orderId: UUID) => void;
}

const REPLAY_INTERVAL_MS = 900;

export function RouteReplayControls({
  assignments,
  onStepOrder,
}: RouteReplayControlsProps) {
  const t = useLocalizedText();
  const steps = useMemo(() => buildReplaySteps(assignments), [assignments]);
  const [stepIndex, setStepIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const onStepOrderRef = useRef(onStepOrder);
  onStepOrderRef.current = onStepOrder;

  const safeIndex = steps.length === 0 ? 0 : Math.min(stepIndex, steps.length - 1);
  const currentStep = steps[safeIndex];

  useEffect(() => {
    if (steps.length === 0) {
      setPlaying(false);
      setStepIndex(0);
      return;
    }
    setStepIndex((previous) => Math.min(previous, steps.length - 1));
  }, [steps.length]);

  useEffect(() => {
    if (!playing || steps.length <= 1) return;
    if (safeIndex >= steps.length - 1) {
      setPlaying(false);
      return;
    }
    const timer = window.setTimeout(() => {
      const next = Math.min(safeIndex + 1, steps.length - 1);
      setStepIndex(next);
      const step = steps[next];
      if (step) onStepOrderRef.current?.(step.orderId);
    }, REPLAY_INTERVAL_MS);
    return () => window.clearTimeout(timer);
  }, [playing, safeIndex, steps]);

  const goToStep = (nextIndex: number) => {
    if (steps.length === 0) return;
    const clamped = Math.max(0, Math.min(nextIndex, steps.length - 1));
    setStepIndex(clamped);
    const step = steps[clamped];
    if (step) onStepOrder?.(step.orderId);
  };

  const togglePlay = () => {
    if (steps.length <= 1) return;
    if (playing) {
      setPlaying(false);
      return;
    }
    if (safeIndex >= steps.length - 1) {
      goToStep(0);
    }
    setPlaying(true);
  };

  return (
    <section
      className="replay-controls"
      aria-label={t("overview.replay.label")}
      data-testid="replay-controls"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 8,
        padding: "12px 16px",
        borderTop: "1px solid var(--border)",
      }}
    >
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          gap: 8,
        }}
      >
        <div style={{ flex: "1 1 220px", minWidth: 0 }}>
          <p className="eyebrow" style={{ marginBottom: 2 }}>
            {t("overview.replay.title")}
          </p>
          <span className="muted-copy" data-testid="replay-step-label">
            {currentStep
              ? t("overview.replay.step", {
                  current: safeIndex + 1,
                  total: steps.length,
                  order: `...${shortId(currentStep.orderId, 3)}`,
                  time: formatCairoTime(currentStep.plannedDeliveryAt),
                })
              : t("overview.replay.empty")}
          </span>
        </div>
        <div className="button-row">
          <button
            type="button"
            className="button button--secondary button--sm"
            onClick={() => goToStep(safeIndex - 1)}
            disabled={steps.length === 0 || safeIndex <= 0}
            aria-label={t("overview.replay.previous")}
            data-testid="replay-prev"
          >
            <span aria-hidden="true">‹</span>
          </button>
          <button
            type="button"
            className="button button--secondary button--sm"
            onClick={togglePlay}
            disabled={steps.length <= 1}
            aria-label={playing ? t("overview.replay.pause") : t("overview.replay.play")}
            data-testid="replay-play"
            aria-pressed={playing}
          >
            {playing ? t("overview.replay.pause") : t("overview.replay.play")}
          </button>
          <button
            type="button"
            className="button button--secondary button--sm"
            onClick={() => goToStep(safeIndex + 1)}
            disabled={steps.length === 0 || safeIndex >= steps.length - 1}
            aria-label={t("overview.replay.next")}
            data-testid="replay-next"
          >
            <span aria-hidden="true">›</span>
          </button>
        </div>
      </div>

      <input
        type="range"
        min={0}
        max={Math.max(0, steps.length - 1)}
        step={1}
        value={safeIndex}
        disabled={steps.length === 0}
        aria-label={t("overview.replay.sliderLabel")}
        data-testid="replay-slider"
        onChange={(event) => goToStep(Number(event.target.value))}
        style={{ width: "100%" }}
      />
      <span className="muted-copy">{t("overview.replay.modeNote")}</span>
    </section>
  );
}
