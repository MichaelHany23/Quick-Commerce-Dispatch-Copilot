"""Strict raw model output parser for the DispatchIQ copilot (C03)."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import ValidationError

from dispatchiq_copilot.actions import CopilotProposalOutcome, OutcomeAdapter

ParseErrorCode = Literal["empty_response", "malformed_json", "schema_validation_failed"]


class ModelParseError(Exception):
    """Typed failure raised when raw LLM output does not satisfy the strict outcome schema."""

    def __init__(self, code: ParseErrorCode, detail: str) -> None:
        super().__init__(detail)
        self.code: ParseErrorCode = code
        self.detail: str = detail


def parse_model_output(raw_text: str) -> CopilotProposalOutcome:
    """Parse and strictly validate raw LLM text into a ``CopilotProposalOutcome``.

    Rejects empty responses, malformed JSON, non-object JSON, extra fields, and any action
    outside the allowlist. Never silently coerces invalid output into a valid action.
    """
    stripped = raw_text.strip()
    if not stripped:
        raise ModelParseError("empty_response", "Model returned an empty response.")

    try:
        decoded = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ModelParseError(
            "malformed_json",
            f"Model output is not valid JSON (line {exc.lineno}, col {exc.colno}).",
        ) from exc

    if not isinstance(decoded, dict):
        raise ModelParseError(
            "malformed_json",
            "Model output must be a single JSON object.",
        )

    try:
        return OutcomeAdapter.validate_python(decoded)
    except ValidationError as exc:
        error_count = len(exc.errors())
        raise ModelParseError(
            "schema_validation_failed",
            f"Model JSON failed strict CopilotProposalOutcome validation ({error_count} error(s)).",
        ) from exc


__all__ = ["ModelParseError", "ParseErrorCode", "parse_model_output"]
