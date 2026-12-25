import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../../src/api/client";

const STORE_ID = "11111111-1111-4111-8111-111111111111";
const PROPOSAL_ID = "22222222-2222-4222-8222-222222222222";
const AUDIT_ID = "33333333-3333-4333-8333-333333333333";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("C04 Copilot API client contract", () => {
  it("sends dry-run message, idempotent confirmation, and 60s undo requests", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch");

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "proposal",
          proposal_id: PROPOSAL_ID,
          outcome: { outcome_type: "action", actions: [] },
          preview: {
            base_plan_version: 5,
            before_assigned_orders: 10,
            after_assigned_orders: 10,
            before_unassigned_orders: 0,
            after_unassigned_orders: 0,
            projected_late_orders_delta: 0,
            affected_entities: ["order:1"],
            summary: "Dry-run preview",
            isolated_from_live_state: true,
          },
          plan_version: 5,
          expires_at: "2026-12-25T10:05:00Z",
          requires_confirmation: true,
          fallback_mode: "none",
          provider_name: "ollama",
          model_name: "qwen2.5:7b-instruct-q4_K_M",
          error_codes: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const msg = await apiClient.copilotMessage({
      text: "Prioritize order 1",
      locale: "en",
      store_id: STORE_ID,
      current_plan_version: 5,
    });
    expect(msg.status).toBe("proposal");
    expect(msg.proposal_id).toBe(PROPOSAL_ID);
    expect(msg.requires_confirmation).toBe(true);

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          proposal_id: PROPOSAL_ID,
          status: "confirmed",
          applied_actions: ["prioritize_order"],
          plan_version: 5,
          job_id: null,
          audit_id: AUDIT_ID,
          undo_supported: true,
          undo_expires_at: "2026-12-25T10:01:00Z",
          undo_limitation_note: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const confirmed = await apiClient.copilotConfirm(
      { proposal_id: PROPOSAL_ID, expected_plan_version: 5 },
      "idem-confirm-1"
    );
    expect(confirmed.status).toBe("confirmed");
    expect(confirmed.undo_supported).toBe(true);
    const confirmInit = fetchMock.mock.calls[1]?.[1] as RequestInit;
    expect((confirmInit.headers as Record<string, string>)["Idempotency-Key"]).toBe(
      "idem-confirm-1"
    );

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          proposal_id: PROPOSAL_ID,
          status: "undone",
          reverted_actions: ["prioritize_order"],
          audit_id: AUDIT_ID,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const undone = await apiClient.copilotUndo(
      { proposal_id: PROPOSAL_ID, expected_plan_version: 5 },
      "idem-undo-1"
    );
    expect(undone.status).toBe("undone");
    const undoInit = fetchMock.mock.calls[2]?.[1] as RequestInit;
    expect((undoInit.headers as Record<string, string>)["Idempotency-Key"]).toBe(
      "idem-undo-1"
    );
  });
});
