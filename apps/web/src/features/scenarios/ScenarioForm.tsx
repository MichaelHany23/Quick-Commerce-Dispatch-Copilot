import { useState, type FormEvent } from "react";
import type { ScenarioRunRequest, ScenarioSolverMode, UUID } from "../../api/types";
import { Icon } from "../../components";
import { useLocalizedText } from "../overview/useLocalizedText";

export interface ScenarioFormProps {
  storeId: UUID;
  basePlanVersion: number;
  isSubmitting: boolean;
  errorMessage: string | null;
  onSubmit: (request: ScenarioRunRequest) => void;
}

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function ScenarioForm({
  storeId,
  basePlanVersion,
  isSubmitting,
  errorMessage,
  onSubmit,
}: ScenarioFormProps) {
  const t = useLocalizedText();
  const [name, setName] = useState("");
  const [demandMultiplier, setDemandMultiplier] = useState("1.2");
  const [solverMode, setSolverMode] = useState<ScenarioSolverMode>("ortools_with_fallback");
  const [unavailableInput, setUnavailableInput] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = name.trim();
    const parsedMultiplier = Number(demandMultiplier);

    if (
      !trimmedName ||
      Number.isNaN(parsedMultiplier) ||
      parsedMultiplier < 0.25 ||
      parsedMultiplier > 3.0
    ) {
      setValidationError(t("scenarios.form.validationError"));
      return;
    }

    const rawRiderIds = unavailableInput
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);

    if (rawRiderIds.some((id) => !UUID_PATTERN.test(id))) {
      setValidationError(t("scenarios.form.validationError"));
      return;
    }

    setValidationError(null);
    onSubmit({
      name: trimmedName,
      store_id: storeId,
      base_plan_version: basePlanVersion,
      demand_multiplier: parsedMultiplier,
      unavailable_rider_ids: rawRiderIds,
      solver_mode: solverMode,
    });
  };

  return (
    <section className="panel" data-testid="scenario-form-panel">
      <div className="panel-header">
        <div>
          <p className="eyebrow">{t("scenarios.form.eyebrow")}</p>
          <h2>{t("scenarios.form.title")}</h2>
        </div>
        <span className="chip" data-testid="scenario-base-version">
          {t("scenarios.form.basePlanVersion", { version: basePlanVersion })}
        </span>
      </div>
      <form className="panel-body form-grid" onSubmit={handleSubmit} noValidate>
        <label className="form-field">
          <span>{t("scenarios.form.name")}</span>
          <input
            type="text"
            className="input"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("scenarios.form.namePlaceholder")}
            data-testid="scenario-name-input"
            required
          />
        </label>

        <label className="form-field">
          <span>{t("scenarios.form.demandMultiplier")}</span>
          <input
            type="number"
            className="input"
            step="0.05"
            min="0.25"
            max="3.0"
            value={demandMultiplier}
            onChange={(event) => setDemandMultiplier(event.target.value)}
            data-testid="scenario-multiplier-input"
          />
        </label>

        <label className="form-field">
          <span>{t("scenarios.form.solverMode")}</span>
          <select
            className="select"
            value={solverMode}
            onChange={(event) => setSolverMode(event.target.value as ScenarioSolverMode)}
            data-testid="scenario-solver-select"
          >
            <option value="ortools_with_fallback">{t("scenarios.form.solver.ortools")}</option>
            <option value="greedy_only">{t("scenarios.form.solver.greedy")}</option>
          </select>
        </label>

        <label className="form-field">
          <span>{t("scenarios.form.unavailableRiders")}</span>
          <input
            type="text"
            className="input"
            value={unavailableInput}
            onChange={(event) => setUnavailableInput(event.target.value)}
            placeholder={t("scenarios.form.unavailableRidersPlaceholder")}
            data-testid="scenario-unavailable-input"
          />
        </label>

        {(validationError || errorMessage) && (
          <div className="callout callout--warning" role="alert" data-testid="scenario-form-error">
            <Icon name="alert" size={16} />
            <p>{validationError ?? errorMessage}</p>
          </div>
        )}

        <div className="button-row">
          <button
            type="submit"
            className="button button--primary"
            disabled={isSubmitting}
            data-testid="scenario-submit-button"
          >
            <Icon name="play" size={15} />
            {isSubmitting ? t("scenarios.form.submitting") : t("scenarios.form.submit")}
          </button>
        </div>
      </form>
    </section>
  );
}
