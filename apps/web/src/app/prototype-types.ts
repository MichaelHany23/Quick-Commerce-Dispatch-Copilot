import type { MockScenario } from "../api/mock-adapter";
import type { TriggerType, UUID } from "../api/types";

export type ThemeMode = "dark" | "light";

export interface StoreOption {
  id: UUID;
  name: string;
  area: string;
  code: string;
}

export type EventSeverity = "info" | "success" | "warning" | "danger";

export interface PrototypeEvent {
  id: string;
  type: string;
  severity: EventSeverity;
  message: string;
  occurredAt: string;
}

export interface AuditEntry {
  id: string;
  actor: string;
  action: string;
  target: string;
  detail: string;
  occurredAt: string;
}

export interface PrototypeActionResult {
  ok: boolean;
  error?: string;
}

export interface PrototypeSuggestion {
  label: string;
  prompt: string;
  scenario: MockScenario;
}

export type CopilotAction =
  | {
      type: "rider_unavailable";
      rider_id: UUID;
      rider_label: string;
      duration_minutes: number;
      reason: string;
    }
  | {
      type: "order_priority";
      order_id: UUID;
      order_label: string;
      previous_priority: number;
      priority: number;
    }
  | {
      type: "manual_replan";
      trigger: TriggerType;
    };

export interface CopilotMetricSnapshot {
  on_time_rate: string;
  late_orders: string;
  unassigned_orders: string;
  total_cost: string;
}

export interface CopilotProposalPreview {
  before: CopilotMetricSnapshot;
  after: CopilotMetricSnapshot;
  plan_diff: string[];
}

export type CopilotProposalStatus =
  | "pending"
  | "confirmed"
  | "cancelled"
  | "expired"
  | "stale";

export interface CopilotProposal {
  id: string;
  action: CopilotAction;
  title: string;
  summary: string;
  preview: CopilotProposalPreview;
  plan_version: number;
  expires_at: string;
  requires_confirmation: true;
  status: CopilotProposalStatus;
  outcome_job_id: UUID | null;
  conflict_message: string | null;
}

export interface CopilotMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  occurred_at: string;
}
