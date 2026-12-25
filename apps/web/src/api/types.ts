export type UUID = string;

export interface GeoJSONPointDTO {
  type: "Point";
  coordinates: [number, number];
}

export interface RiderCapacityDTO {
  max_orders: number;
  max_weight_g: number;
}

export type VehicleType = "scooter" | "motorbike" | "bicycle" | "car";

export type RiderStatus = "available" | "unavailable" | "offline";

export interface RiderResponse {
  id: UUID;
  store_id: UUID;
  vehicle_type: VehicleType;
  capacity: RiderCapacityDTO;
  shift_start: string;
  shift_end: string;
  status: RiderStatus;
  is_busy: boolean;
  active_orders_count: number;
  active_weight_g: number;
  current_location: GeoJSONPointDTO;
  active_plan_id: UUID | null;
  location_updated_at: string | null;
}

export interface RiderListResponse {
  items: RiderResponse[];
  next_cursor: string | null;
}

export interface OrderItemDTO {
  sku: string;
  name: string;
  quantity: number;
  unit_weight_g: number;
}

export type OrderStatus = "created" | "accepted" | "picked_up" | "delivered" | "cancelled";

export interface OrderResponse {
  id: UUID;
  store_id: UUID;
  customer_location: GeoJSONPointDTO;
  created_at: string;
  ready_at: string;
  promised_by: string;
  items: OrderItemDTO[];
  weight_g: number;
  status: OrderStatus;
  priority: number;
}

export interface OrderListResponse {
  items: OrderResponse[];
  next_cursor: string | null;
}

export interface AssignmentExplanationDTO {
  marginal_cost_s: number;
  next_best_rider_id: UUID | null;
  slack_s: number;
  binding_constraints: string[];
}

export interface AssignmentDTO {
  plan_id: UUID;
  plan_version: number;
  order_id: UUID;
  rider_id: UUID;
  sequence: number;
  planned_pickup_at: string;
  planned_delivery_at: string;
  explanation: AssignmentExplanationDTO;
}

export interface UnassignedOrderDTO {
  order_id: UUID;
  reason_code: string;
  detail: string;
}

export interface ObjectiveBreakdownDTO {
  lateness_s: number;
  travel_time_s: number;
  unassigned_count: number;
  workload_imbalance_s: number;
  total_cost: number;
}

export type TriggerType =
  | "scheduled"
  | "order_ingested"
  | "rider_unavailable"
  | "order_cancelled"
  | "manual_replan"
  | "copilot_confirmed"
  | "simulator";

export type PlanStatus = "queued" | "running" | "succeeded" | "degraded" | "failed";

export type DegradedReason =
  | "timeout_incumbent"
  | "heuristic_fallback"
  | "prior_plan_retained"
  | "travel_time_fallback";

export interface PlanSummaryDTO {
  id: UUID;
  store_id: UUID;
  version: number;
  created_at: string;
  trigger: TriggerType;
  status: PlanStatus;
  degraded: boolean;
  degraded_reason: DegradedReason | null;
  solver_name: string;
  solver_time_ms: number;
  input_event_watermark: number;
  objective: ObjectiveBreakdownDTO | null;
  assignments: AssignmentDTO[];
  unassigned_orders: UnassignedOrderDTO[];
}

export interface PlanCurrentResponse {
  status: "no_plan" | PlanStatus;
  server_time: string;
  plan: PlanSummaryDTO | null;
}

export interface KPIResponse {
  status: "ok" | "no_data";
  store_id: UUID | null;
  plan_version: number | null;
  from_utc: string;
  to_utc: string;
  total_orders: number;
  delivered_orders: number;
  late_orders: number;
  on_time_rate: number | null;
  avg_lateness_s: number | null;
  total_distance_m: number | null;
  distance_per_order_m: number | null;
  rider_utilization: number | null;
  freshness_status: FreshnessStatus;
  generated_at: string;
}

export type FreshnessStatus = "fresh" | "stale" | "missing" | "baseline_fallback";

export interface ForecastBucketDTO {
  zone_id: string;
  h3_resolution: number;
  bucket_start: string;
  horizon_minutes: number;
  yhat: number;
  yhat_lower: number | null;
  yhat_upper: number | null;
}

export interface ForecastResponse {
  model_version: string | null;
  generated_at: string | null;
  freshness_status: FreshnessStatus;
  buckets: ForecastBucketDTO[];
}

export interface JobStatusResponse {
  job_id: UUID;
  job_type: string;
  store_id: UUID;
  status: PlanStatus;
  expected_plan_version: number | null;
  result_plan_id: UUID | null;
  error_code: string | null;
  error_detail: string | null;
  attempts: number;
  created_at: string;
  updated_at: string;
}

export interface ReplanAcceptedResponse {
  job_id: UUID;
  status: PlanStatus;
  store_id: UUID;
  expected_plan_version: number | null;
}

export interface ReplanRequest {
  store_id: UUID;
  trigger: TriggerType;
  expected_plan_version: number | null;
}

export interface RiderAvailabilityRequest {
  expected_plan_version: number;
  status: "available" | "unavailable";
  unavailable_until?: string | null;
  reason?: string | null;
}

export interface RiderCapacityPatchRequest {
  expected_plan_version: number;
  capacity: RiderCapacityDTO;
}

export interface OrderPriorityPatchRequest {
  expected_plan_version: number;
  priority: number;
}

export type UserRole = "viewer" | "dispatcher" | "admin";

export interface AuthMeResponse {
  actor_id: string;
  roles: UserRole[];
  store_ids: UUID[] | null;
  expires_at: string;
}

export interface HealthResponse {
  status: "ok";
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  database: "ok" | "unavailable";
  worker_queue: "ok" | "degraded" | "unavailable";
}

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  code: string;
  request_id: UUID;
  errors?: FieldError[];
}

export interface FieldError {
  field: string;
  message: string;
  code: string;
}

export interface SSEEventData {
  schema_version: 1;
  event_type: string;
  occurred_at: string;
  store_id: UUID | null;
  resource_id: UUID | null;
  plan_version: number | null;
  job_id: UUID | null;
}

export interface OrderDetailResponse {
  order: OrderResponse;
  assignment: AssignmentDTO | null;
  late_risk_score: number | null;
}

export interface OrderCreateRequest {
  order_id?: UUID | null;
  store_id: UUID;
  customer_location: GeoJSONPointDTO;
  created_at: string;
  ready_at: string;
  promised_by: string;
  items: OrderItemDTO[];
  weight_g: number;
  priority?: number;
}

export type SolverMode = "greedy_only" | "ortools_with_fallback" | "ortools_only";

export type ScenarioSolverMode = "greedy_only" | "ortools_with_fallback";

export interface ScenarioRunRequest {
  name: string;
  store_id: UUID;
  base_plan_version: number;
  demand_multiplier: number;
  unavailable_rider_ids: UUID[];
  solver_mode: ScenarioSolverMode;
}

export interface ScenarioComparisonDTO {
  base_plan_version: number;
  base_assigned_orders: number;
  scenario_assigned_orders: number;
  base_unassigned_orders: number;
  scenario_unassigned_orders: number;
  projected_late_orders_delta: number;
  isolated_from_live_state: boolean;
}

export interface ScenarioDetailResponse {
  scenario_id: UUID;
  name: string;
  store_id: UUID;
  status: PlanStatus;
  created_at: string;
  created_by: string;
  demand_multiplier: number;
  unavailable_rider_ids: UUID[];
  solver_mode: string;
  comparison: ScenarioComparisonDTO;
}

export interface ScenarioListResponse {
  items: ScenarioDetailResponse[];
}

export interface AuditEntryDTO {
  id: UUID;
  occurred_at: string;
  actor_id: string;
  actor_role: string;
  store_id: UUID | null;
  action: string;
  resource_type: string;
  resource_id: string;
  correlation_id: string;
  before_ref: Record<string, unknown> | null;
  after_ref: Record<string, unknown> | null;
}

export interface AuditListResponse {
  items: AuditEntryDTO[];
}

export interface AdminSettingsDTO {
  config_version: number;
  solver_time_limit_ms: number;
  lateness_weight: number;
  travel_time_weight: number;
  unassigned_penalty: number;
  stability_penalty: number;
  solver_mode: SolverMode;
  enable_heuristic_fallback: boolean;
  updated_at: string;
  updated_by: string;
}

export interface AdminSettingsPatchRequest {
  solver_time_limit_ms?: number;
  lateness_weight?: number;
  travel_time_weight?: number;
  unassigned_penalty?: number;
  stability_penalty?: number;
  solver_mode?: SolverMode;
  enable_heuristic_fallback?: boolean;
}

export interface CopilotMessageRequest {
  text: string;
  locale?: string;
  store_id: UUID;
  current_plan_version: number;
  request_id?: UUID;
}

export interface CopilotDryRunDiffDTO {
  base_plan_version: number;
  before_assigned_orders: number;
  after_assigned_orders: number;
  before_unassigned_orders: number;
  after_unassigned_orders: number;
  projected_late_orders_delta: number;
  affected_entities: string[];
  summary: string;
  isolated_from_live_state: boolean;
}

export interface CopilotMessageResponse {
  status: "proposal" | "read_only" | "clarify" | "refuse" | "fallback_structured_form";
  proposal_id: UUID | null;
  outcome: Record<string, unknown> | null;
  preview: CopilotDryRunDiffDTO | null;
  plan_version: number;
  expires_at: string | null;
  requires_confirmation: boolean;
  fallback_mode: "none" | "remote_api" | "structured_form";
  provider_name: string;
  model_name: string | null;
  error_codes: string[];
}

export interface CopilotConfirmRequest {
  proposal_id: UUID;
  expected_plan_version: number;
}

export interface CopilotConfirmResponse {
  proposal_id: UUID;
  status: "confirmed";
  applied_actions: string[];
  plan_version: number;
  job_id: UUID | null;
  audit_id: UUID;
  undo_supported: boolean;
  undo_expires_at: string | null;
  undo_limitation_note: string | null;
}

export interface CopilotUndoRequest {
  proposal_id: UUID;
  expected_plan_version: number;
}

export interface CopilotUndoResponse {
  proposal_id: UUID;
  status: "undone";
  reverted_actions: string[];
  audit_id: UUID;
}

export type MockScenario = "populated" | "empty" | "error" | "loading" | "no_plan" | "degraded" | "stale";
