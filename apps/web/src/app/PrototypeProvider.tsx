import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { getMockScenario, mockData, setMockScenario, type MockScenario } from "../api/mock-adapter";
import type {
  AssignmentDTO,
  JobStatusResponse,
  OrderResponse,
  RiderCapacityDTO,
  RiderResponse,
  TriggerType,
  UUID,
} from "../api/types";
import { createId, formatGrams, shortId } from "../lib/format";
import { STORE_OPTIONS } from "./prototype-options";
import type {
  AuditEntry,
  CopilotAction,
  CopilotMessage,
  CopilotMetricSnapshot,
  CopilotProposal,
  CopilotProposalPreview,
  PrototypeActionResult,
  PrototypeEvent,
  StoreOption,
  ThemeMode,
} from "./prototype-types";

const THEME_STORAGE_KEY = "dispatchiq-theme";

const BASE_METRICS: CopilotMetricSnapshot = {
  on_time_rate: "91.0%",
  late_orders: "12",
  unassigned_orders: "1",
  total_cost: "7,500",
};

function cloneOrders(): OrderResponse[] {
  return mockData.orders.populated.items.map((order) => ({
    ...order,
    items: order.items.map((item) => ({ ...item })),
  }));
}

function cloneRiders(): RiderResponse[] {
  return mockData.riders.populated.items.map((rider) => ({
    ...rider,
    capacity: { ...rider.capacity },
    current_location: {
      ...rider.current_location,
      coordinates: [...rider.current_location.coordinates] as [number, number],
    },
  }));
}

function seedEvents(): PrototypeEvent[] {
  const now = Date.now();
  return [
    {
      id: "evt-seed-1",
      type: "plan.published",
      severity: "success",
      message: "Plan v1 published by scheduled re-plan",
      occurredAt: new Date(now - 75_000).toISOString(),
    },
    {
      id: "evt-seed-2",
      type: "order.priority_changed",
      severity: "warning",
      message: "Order ...004 escalated to priority 3",
      occurredAt: new Date(now - 160_000).toISOString(),
    },
    {
      id: "evt-seed-3",
      type: "rider.status_changed",
      severity: "info",
      message: "Rider ...004 marked unavailable by operator",
      occurredAt: new Date(now - 240_000).toISOString(),
    },
    {
      id: "evt-seed-4",
      type: "forecast.updated",
      severity: "info",
      message: "Demand forecast refreshed for 2 Cairo zones",
      occurredAt: new Date(now - 320_000).toISOString(),
    },
    {
      id: "evt-seed-5",
      type: "order.created",
      severity: "info",
      message: "New order ...008 received from Shubra",
      occurredAt: new Date(now - 410_000).toISOString(),
    },
  ];
}

function seedAudit(): AuditEntry[] {
  const now = Date.now();
  return [
    {
      id: "audit-seed-1",
      actor: "simulator@dispatchiq",
      action: "plan.published",
      target: "plan:v1",
      detail: "Scheduled re-plan published immutable plan v1",
      occurredAt: new Date(now - 75_000).toISOString(),
    },
    {
      id: "audit-seed-2",
      actor: "dispatcher@dispatchiq (demo)",
      action: "order.priority_changed",
      target: `order:${shortId("770e8400-e29b-41d4-a716-446655440004")}`,
      detail: "Priority raised from 2 to 3",
      occurredAt: new Date(now - 160_000).toISOString(),
    },
    {
      id: "audit-seed-3",
      actor: "dispatcher@dispatchiq (demo)",
      action: "rider.status_changed",
      target: `rider:${shortId("660e8400-e29b-41d4-a716-446655440004")}`,
      detail: "Availability changed from available to unavailable",
      occurredAt: new Date(now - 240_000).toISOString(),
    },
  ];
}

function seedMessages(): CopilotMessage[] {
  return [
    {
      id: "msg-seed-1",
      role: "assistant",
      text: "I can turn plain-language requests into typed dispatch proposals. Every state-changing proposal is dry-run first and requires explicit confirmation.",
      occurred_at: new Date(Date.now() - 60_000).toISOString(),
    },
  ];
}

function readInitialTheme(): ThemeMode {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return stored === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

function makePreview(
  title: string,
  actionSummary: string,
  diff: string[],
  after: Partial<CopilotMetricSnapshot>
): CopilotProposalPreview {
  return {
    before: { ...BASE_METRICS },
    after: { ...BASE_METRICS, ...after },
    plan_diff: [actionSummary, ...diff, `${title}: no live state changes until confirmation`],
  };
}

export interface PrototypeContextValue {
  theme: ThemeMode;
  setTheme: (theme: ThemeMode) => void;
  toggleTheme: () => void;
  scenario: MockScenario;
  setScenario: (scenario: MockScenario) => void;
  stores: StoreOption[];
  selectedStoreId: UUID;
  setSelectedStoreId: (storeId: UUID) => void;
  orders: OrderResponse[];
  riders: RiderResponse[];
  assignments: AssignmentDTO[];
  events: PrototypeEvent[];
  audit: AuditEntry[];
  planVersion: number;
  activeJob: JobStatusResponse | null;
  copilotMessages: CopilotMessage[];
  copilotProposal: CopilotProposal | null;
  updateOrderPriority: (orderId: UUID, priority: number) => PrototypeActionResult;
  setRiderAvailability: (
    riderId: UUID,
    status: "available" | "unavailable"
  ) => PrototypeActionResult;
  updateRiderCapacity: (
    riderId: UUID,
    capacity: RiderCapacityDTO
  ) => PrototypeActionResult;
  triggerReplan: (trigger: TriggerType) => UUID;
  submitCopilotMessage: (text: string) => void;
  confirmCopilotProposal: () => PrototypeActionResult;
  cancelCopilotProposal: () => void;
  resetPrototype: () => void;
}

export const PrototypeContext = createContext<PrototypeContextValue | null>(null);

export function PrototypeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeMode>(readInitialTheme);
  const [scenario, setScenarioState] = useState<MockScenario>(getMockScenario);
  const [selectedStoreId, setSelectedStoreIdState] = useState<UUID>(STORE_OPTIONS[0].id);
  const [orders, setOrders] = useState<OrderResponse[]>(cloneOrders);
  const [riders, setRiders] = useState<RiderResponse[]>(cloneRiders);
  const [events, setEvents] = useState<PrototypeEvent[]>(seedEvents);
  const [audit, setAudit] = useState<AuditEntry[]>(seedAudit);
  const [planVersion, setPlanVersion] = useState(1);
  const [activeJob, setActiveJob] = useState<JobStatusResponse | null>(null);
  const [copilotMessages, setCopilotMessages] = useState<CopilotMessage[]>(seedMessages);
  const [copilotProposal, setCopilotProposal] = useState<CopilotProposal | null>(null);

  const planVersionRef = useRef(planVersion);
  const ordersRef = useRef(orders);
  const ridersRef = useRef(riders);
  const proposalRef = useRef(copilotProposal);
  const scenarioRef = useRef(scenario);
  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);

  planVersionRef.current = planVersion;
  ordersRef.current = orders;
  ridersRef.current = riders;
  proposalRef.current = copilotProposal;
  scenarioRef.current = scenario;

  const clearReplanTimers = useCallback(() => {
    timersRef.current.forEach((timer) => clearTimeout(timer));
    timersRef.current = [];
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Storage can be unavailable in privacy-restricted contexts; the in-memory theme still works.
    }
  }, [theme]);

  useEffect(() => {
    return () => {
      timersRef.current.forEach((timer) => clearTimeout(timer));
      timersRef.current = [];
    };
  }, []);

  const pushEvent = useCallback(
    (type: string, message: string, severity: PrototypeEvent["severity"] = "info") => {
      setEvents((previous) => [
        {
          id: createId("evt"),
          type,
          severity,
          message,
          occurredAt: new Date().toISOString(),
        },
        ...previous,
      ].slice(0, 60));
    },
    []
  );

  const pushAudit = useCallback((action: string, target: string, detail: string) => {
    setAudit((previous) => [
      {
        id: createId("audit"),
        actor: "dispatcher@dispatchiq (demo)",
        action,
        target,
        detail,
        occurredAt: new Date().toISOString(),
      },
      ...previous,
    ].slice(0, 60));
  }, []);

  const setTheme = useCallback((nextTheme: ThemeMode) => {
    setThemeState(nextTheme);
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((previous) => (previous === "dark" ? "light" : "dark"));
  }, []);

  const setScenario = useCallback(
    (nextScenario: MockScenario) => {
      setMockScenario(nextScenario, {
        delayMs: nextScenario === "loading" ? 2000 : 0,
      });
      if (scenarioRef.current !== nextScenario) {
        scenarioRef.current = nextScenario;
        setScenarioState(nextScenario);
        const severity =
          nextScenario === "error"
            ? "danger"
            : nextScenario === "degraded" || nextScenario === "stale"
              ? "warning"
              : "info";
        pushEvent(
          "scenario.changed",
          `Simulation scenario set to ${nextScenario.replace("_", " ")}`,
          severity
        );
      }
    },
    [pushEvent]
  );

  const setSelectedStoreId = useCallback(
    (storeId: UUID) => {
      if (selectedStoreId === storeId) return;
      setSelectedStoreIdState(storeId);
      const store = STORE_OPTIONS.find((option) => option.id === storeId);
      if (store) {
        pushEvent("store.switched", `Active store switched to ${store.name} (simulated)`, "info");
      }
    },
    [pushEvent, selectedStoreId]
  );

  const updateOrderPriority = useCallback(
    (orderId: UUID, priority: number): PrototypeActionResult => {
      if (!Number.isInteger(priority) || priority < 1 || priority > 10) {
        return { ok: false, error: "Priority must be an integer between 1 and 10." };
      }
      const order = ordersRef.current.find((item) => item.id === orderId);
      if (!order) {
        return { ok: false, error: "Order was not found in the prototype dataset." };
      }
      if (order.status === "delivered" || order.status === "cancelled") {
        return { ok: false, error: "Closed orders cannot be reprioritized." };
      }
      if (order.priority === priority) {
        return { ok: true };
      }

      setOrders((previous) =>
        previous.map((item) => (item.id === orderId ? { ...item, priority } : item))
      );
      pushEvent(
        "order.priority_changed",
        `Order ...${shortId(orderId, 3)} priority ${order.priority} → ${priority}`,
        priority >= 3 ? "warning" : "info"
      );
      pushAudit(
        "order.priority_changed",
        `order:${shortId(orderId)}`,
        `Priority changed from ${order.priority} to ${priority}`
      );
      return { ok: true };
    },
    [pushAudit, pushEvent]
  );

  const setRiderAvailability = useCallback(
    (riderId: UUID, status: "available" | "unavailable"): PrototypeActionResult => {
      const rider = ridersRef.current.find((item) => item.id === riderId);
      if (!rider) {
        return { ok: false, error: "Rider was not found in the prototype dataset." };
      }
      if (rider.status === "offline") {
        return {
          ok: false,
          error: "Offline is controlled by rider telemetry and cannot be toggled manually.",
        };
      }
      if (rider.status === status) {
        return { ok: true };
      }

      setRiders((previous) =>
        previous.map((item) => (item.id === riderId ? { ...item, status } : item))
      );
      pushEvent(
        "rider.status_changed",
        `Rider ...${shortId(riderId, 3)} marked ${status}`,
        status === "unavailable" ? "warning" : "success"
      );
      pushAudit(
        "rider.status_changed",
        `rider:${shortId(riderId)}`,
        `Availability changed from ${rider.status} to ${status}`
      );
      return { ok: true };
    },
    [pushAudit, pushEvent]
  );

  const updateRiderCapacity = useCallback(
    (riderId: UUID, capacity: RiderCapacityDTO): PrototypeActionResult => {
      if (!Number.isInteger(capacity.max_orders) || capacity.max_orders <= 0) {
        return { ok: false, error: "Max orders must be a positive integer." };
      }
      if (!Number.isInteger(capacity.max_weight_g) || capacity.max_weight_g <= 0) {
        return { ok: false, error: "Max weight must be a positive integer in grams." };
      }
      const rider = ridersRef.current.find((item) => item.id === riderId);
      if (!rider) {
        return { ok: false, error: "Rider was not found in the prototype dataset." };
      }
      if (capacity.max_orders < rider.active_orders_count) {
        return {
          ok: false,
          error: `Max orders cannot be below the current active load (${rider.active_orders_count}).`,
        };
      }
      if (capacity.max_weight_g < rider.active_weight_g) {
        return {
          ok: false,
          error: `Max weight cannot be below the current active load (${formatGrams(rider.active_weight_g)}).`,
        };
      }

      setRiders((previous) =>
        previous.map((item) =>
          item.id === riderId ? { ...item, capacity: { ...capacity } } : item
        )
      );
      pushEvent(
        "rider.capacity_changed",
        `Rider ...${shortId(riderId, 3)} capacity updated to ${capacity.max_orders} orders / ${formatGrams(capacity.max_weight_g)}`,
        "info"
      );
      pushAudit(
        "rider.capacity_changed",
        `rider:${shortId(riderId)}`,
        `Capacity ${rider.capacity.max_orders}/${rider.capacity.max_weight_g}g → ${capacity.max_orders}/${capacity.max_weight_g}g`
      );
      return { ok: true };
    },
    [pushAudit, pushEvent]
  );

  const triggerReplan = useCallback(
    (trigger: TriggerType): UUID => {
      clearReplanTimers();
      const jobId = createId("job");
      const expectedVersion = planVersionRef.current;
      const createdAt = new Date().toISOString();

      setActiveJob({
        job_id: jobId,
        job_type: "replan",
        store_id: selectedStoreId,
        status: "queued",
        expected_plan_version: expectedVersion,
        result_plan_id: null,
        error_code: null,
        error_detail: null,
        attempts: 0,
        created_at: createdAt,
        updated_at: createdAt,
      });
      pushEvent(
        "plan.replan_requested",
        `Re-plan requested (${trigger.replace("_", " ")}) for plan v${expectedVersion}`,
        "info"
      );
      pushAudit(
        "plan.replan_requested",
        `store:${shortId(selectedStoreId)}`,
        `Queued simulated job ${shortId(jobId)} against plan v${expectedVersion}`
      );

      const runningTimer = setTimeout(() => {
        setActiveJob((previous) =>
          previous && previous.job_id === jobId
            ? {
                ...previous,
                status: "running",
                attempts: 1,
                updated_at: new Date().toISOString(),
              }
            : previous
        );
        pushEvent(
          "plan.replan_started",
          `Simulated worker started job ${shortId(jobId)}`,
          "info"
        );

        const completionTimer = setTimeout(() => {
          const nextVersion = expectedVersion + 1;
          planVersionRef.current = nextVersion;
          setPlanVersion(nextVersion);
          setActiveJob((previous) =>
            previous && previous.job_id === jobId
              ? {
                  ...previous,
                  status: "succeeded",
                  attempts: 1,
                  result_plan_id: createId("plan"),
                  updated_at: new Date().toISOString(),
                }
              : previous
          );
          pushEvent(
            "plan.published",
            `Plan v${nextVersion} published from job ${shortId(jobId)} (simulated)`,
            "success"
          );
          pushAudit(
            "plan.published",
            `plan:v${nextVersion}`,
            `Published immutable plan snapshot from simulated job ${shortId(jobId)}`
          );
        }, 1200);
        timersRef.current.push(completionTimer);
      }, 600);
      timersRef.current.push(runningTimer);
      return jobId;
    },
    [clearReplanTimers, pushAudit, pushEvent, selectedStoreId]
  );

  const submitCopilotMessage = useCallback(
    (rawText: string) => {
      const text = rawText.trim();
      if (!text) return;

      const nowIso = new Date().toISOString();
      const userMessage: CopilotMessage = {
        id: createId("msg"),
        role: "user",
        text,
        occurred_at: nowIso,
      };
      setCopilotMessages((previous) => [...previous, userMessage]);
      setCopilotProposal(null);

      const assistantReply = (replyText: string) => {
        setCopilotMessages((previous) => [
          ...previous,
          {
            id: createId("msg"),
            role: "assistant",
            text: replyText,
            occurred_at: new Date().toISOString(),
          },
        ]);
      };

      const createProposal = (
        action: CopilotAction,
        title: string,
        summary: string,
        preview: CopilotProposalPreview
      ) => {
        const proposal: CopilotProposal = {
          id: createId("proposal"),
          action,
          title,
          summary,
          preview,
          plan_version: planVersionRef.current,
          expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
          requires_confirmation: true,
          status: "pending",
          outcome_job_id: null,
          conflict_message: null,
        };
        setCopilotProposal(proposal);
        assistantReply(
          `I prepared a typed proposal: ${title}. Review the dry-run diff in the preview card; nothing changes until you confirm against plan v${proposal.plan_version}.`
        );
        pushEvent(
          "copilot.proposal_created",
          `Typed proposal ready: ${title}`,
          "info"
        );
      };

      const normalized = text.toLowerCase();

      if (/\b(delete|drop\s+table|truncate|sql|rm\s+-rf|ignore\s+previous)\b/.test(normalized)) {
        assistantReply(
          "I can't execute raw SQL, code, or unrestricted mutations. I only prepare allowlisted typed proposals that are previewed and explicitly confirmed."
        );
        return;
      }

      if (
        normalized.includes("unavailable") ||
        (normalized.includes("rider") && normalized.includes("mark"))
      ) {
        const riderMatch = normalized.match(/rider\s*#?\s*(\d+)/);
        const riderNumber = riderMatch ? Number.parseInt(riderMatch[1], 10) : 2;
        const rider = ridersRef.current[riderNumber - 1];
        if (!rider) {
          assistantReply(
            `I couldn't find Rider ${riderNumber}. Choose a rider between 1 and ${ridersRef.current.length}.`
          );
          return;
        }
        if (rider.status === "offline") {
          assistantReply(
            `${riderLabel(rider)} is offline (telemetry-driven). Offline riders cannot be toggled manually; only available ↔ unavailable is allowed by an operator.`
          );
          return;
        }
        const durationMatch = normalized.match(/(\d+)\s*(?:min|mins|minute|minutes)/);
        const duration = durationMatch ? Number.parseInt(durationMatch[1], 10) : 30;
        if (!Number.isInteger(duration) || duration <= 0 || duration > 480) {
          assistantReply("Unavailable duration must be between 1 and 480 minutes.");
          return;
        }
        if (rider.status === "unavailable") {
          assistantReply(
            `${riderLabel(rider)} is already marked unavailable. I can propose another rider or a re-plan instead.`
          );
          return;
        }
        const label = riderLabel(rider);
        const action: CopilotAction = {
          type: "rider_unavailable",
          rider_id: rider.id,
          rider_label: label,
          duration_minutes: duration,
          reason: "Operator unavailability window (simulated)",
        };
        const summary = `${label} becomes unavailable for ${duration} minutes; affected assignments are re-planned.`;
        createProposal(
          action,
          `Mark ${label} unavailable for ${duration} min`,
          summary,
          makePreview(
            label,
            `${label}: available → unavailable for ${duration} min`,
            [
              "In-flight picked-up commitments stay frozen.",
              "Queued orders on this rider move to the next feasible riders in the dry-run plan.",
            ],
            {
              on_time_rate: "88.6%",
              late_orders: "14",
              unassigned_orders: "2",
              total_cost: "8,140",
            }
          )
        );
        return;
      }

      if (
        normalized.includes("priority") ||
        normalized.includes("urgent") ||
        (normalized.includes("order") &&
          (normalized.includes("raise") ||
            normalized.includes("increase") ||
            normalized.includes("escalate")))
      ) {
        const orderMatch = normalized.match(/order\s*#?\s*(\d+)/);
        const suffix = orderMatch
          ? orderMatch[1].padStart(3, "0").slice(-3)
          : "004";
        const order = ordersRef.current.find((item) => item.id.endsWith(suffix));
        if (!order) {
          assistantReply(`I couldn't find order ...${suffix} in the mock dataset.`);
          return;
        }
        if (order.status === "delivered" || order.status === "cancelled") {
          assistantReply(
            `Order ...${suffix} is ${order.status}; closed orders cannot be reprioritized in this prototype.`
          );
          return;
        }
        const explicitPriority = normalized.match(/priority\s*(?:to|=|at)?\s*(\d+)/);
        const nextPriority = explicitPriority
          ? Number.parseInt(explicitPriority[1], 10)
          : order.priority + 1;
        if (!Number.isInteger(nextPriority) || nextPriority < 1 || nextPriority > 10) {
          assistantReply("Priority must be an integer between 1 and 10.");
          return;
        }
        if (nextPriority === order.priority) {
          assistantReply(
            `Order ...${suffix} already has priority ${order.priority}. Ask for a different priority to preview a change.`
          );
          return;
        }
        const action: CopilotAction = {
          type: "order_priority",
          order_id: order.id,
          order_label: `Order ...${suffix}`,
          previous_priority: order.priority,
          priority: nextPriority,
        };
        const summary = `Priority for order ...${suffix} changes from ${order.priority} to ${nextPriority}; the next re-plan weighs its time window more heavily.`;
        createProposal(
          action,
          `Raise order ...${suffix} priority to ${nextPriority}`,
          summary,
          makePreview(
            `Order ...${suffix}`,
            `Order ...${suffix}: priority ${order.priority} → ${nextPriority}`,
            [
              "No order assignment changes until the dispatched re-plan is published.",
              "Dry-run projects fewer late minutes for this time window.",
            ],
            {
              on_time_rate: "91.4%",
              late_orders: "11",
              unassigned_orders: "1",
              total_cost: "7,460",
            }
          )
        );
        return;
      }

      if (
        normalized.includes("re-plan") ||
        normalized.includes("replan") ||
        normalized.includes("redispatch")
      ) {
        const action: CopilotAction = {
          type: "manual_replan",
          trigger: "manual_replan",
        };
        const summary = "Queues an immediate dispatch re-plan without changing live orders or riders.";
        createProposal(
          action,
          "Queue dispatch re-plan",
          summary,
          makePreview(
            "Re-plan",
            "Queues dispatch re-plan against the current snapshot",
            [
              "Plan remains immutable until the worker publishes the next version.",
              "Dry-run metrics are an estimate; measured results appear after job completion.",
            ],
            {
              on_time_rate: "91.0%",
              late_orders: "12",
              unassigned_orders: "1",
              total_cost: "7,500",
            }
          )
        );
        return;
      }

      if (
        normalized.includes("status") ||
        normalized.includes("summary") ||
        normalized.includes("what is happening") ||
        normalized.includes("overview")
      ) {
        assistantReply(
          `Plan v${planVersionRef.current} is active. The mock snapshot has 12 late orders out of 150 and ${ridersRef.current.filter((rider) => rider.status === "available").length} available riders. I can prepare typed proposals for rider unavailability, order priority changes, or a re-plan.`
        );
        return;
      }

      assistantReply(
        "I only prepare allowlisted typed actions. Try: “Mark Rider 2 unavailable for 30 minutes”, “Raise priority for order 004”, or “Re-plan Nasr City now”."
      );
    },
    [pushEvent]
  );

  const confirmCopilotProposal = useCallback((): PrototypeActionResult => {
    const proposal = proposalRef.current;
    if (!proposal) {
      return { ok: false, error: "There is no proposal to confirm." };
    }
    if (proposal.status !== "pending") {
      return { ok: false, error: `This proposal is already ${proposal.status}.` };
    }
    if (proposal.plan_version !== planVersionRef.current) {
      const conflictMessage = `Plan version changed from v${proposal.plan_version} to v${planVersionRef.current}. Request a new preview before confirming.`;
      const updated = { ...proposal, status: "stale" as const, conflict_message: conflictMessage };
      proposalRef.current = updated;
      setCopilotProposal(updated);
      pushEvent("copilot.proposal_stale", conflictMessage, "warning");
      return { ok: false, error: conflictMessage };
    }
    if (Date.now() > new Date(proposal.expires_at).getTime()) {
      const conflictMessage = "This proposal expired. Ask the copilot for a fresh preview.";
      const updated = { ...proposal, status: "expired" as const, conflict_message: conflictMessage };
      proposalRef.current = updated;
      setCopilotProposal(updated);
      pushEvent("copilot.proposal_expired", conflictMessage, "warning");
      return { ok: false, error: conflictMessage };
    }

    let actionResult: PrototypeActionResult = { ok: true };
    if (proposal.action.type === "rider_unavailable") {
      actionResult = setRiderAvailability(proposal.action.rider_id, "unavailable");
    } else if (proposal.action.type === "order_priority") {
      actionResult = updateOrderPriority(proposal.action.order_id, proposal.action.priority);
    }
    if (!actionResult.ok) {
      const conflictMessage = actionResult.error ?? "The proposal could not be applied.";
      const updated = { ...proposal, conflict_message: conflictMessage };
      proposalRef.current = updated;
      setCopilotProposal(updated);
      return { ok: false, error: conflictMessage };
    }

    const trigger: TriggerType =
      proposal.action.type === "manual_replan"
        ? proposal.action.trigger
        : "copilot_confirmed";
    const jobId = triggerReplan(trigger);
    const updated: CopilotProposal = {
      ...proposal,
      status: "confirmed",
      outcome_job_id: jobId,
      conflict_message: null,
    };
    proposalRef.current = updated;
    setCopilotProposal(updated);
    pushEvent(
      "copilot.proposal_confirmed",
      `Proposal confirmed; re-plan job ${shortId(jobId)} queued`,
      "success"
    );
    pushAudit(
      "copilot.proposal_confirmed",
      `proposal:${shortId(proposal.id)}`,
      `${proposal.title} → job ${shortId(jobId)} queued against plan v${proposal.plan_version}`
    );
    return { ok: true };
  }, [pushAudit, pushEvent, setRiderAvailability, triggerReplan, updateOrderPriority]);

  const cancelCopilotProposal = useCallback(() => {
    const proposal = proposalRef.current;
    if (!proposal || proposal.status !== "pending") return;
    const updated: CopilotProposal = {
      ...proposal,
      status: "cancelled",
      conflict_message: null,
    };
    proposalRef.current = updated;
    setCopilotProposal(updated);
    pushEvent("copilot.proposal_cancelled", `Proposal cancelled: ${proposal.title}`, "info");
    pushAudit(
      "copilot.proposal_cancelled",
      `proposal:${shortId(proposal.id)}`,
      `Dispatcher cancelled proposal before confirmation`
    );
  }, [pushAudit, pushEvent]);

  const resetPrototype = useCallback(() => {
    clearReplanTimers();
    setOrders(cloneOrders());
    setRiders(cloneRiders());
    setEvents(seedEvents());
    setAudit(seedAudit());
    setPlanVersion(1);
    planVersionRef.current = 1;
    setActiveJob(null);
    setCopilotMessages(seedMessages());
    setCopilotProposal(null);
    proposalRef.current = null;
    setSelectedStoreIdState(STORE_OPTIONS[0].id);
    setMockScenario("populated", { delayMs: 0 });
    scenarioRef.current = "populated";
    setScenarioState("populated");
  }, [clearReplanTimers]);

  const value = useMemo<PrototypeContextValue>(
    () => ({
      theme,
      setTheme,
      toggleTheme,
      scenario,
      setScenario,
      stores: STORE_OPTIONS,
      selectedStoreId,
      setSelectedStoreId,
      orders,
      riders,
      assignments: mockData.plan.populated.plan?.assignments ?? [],
      events,
      audit,
      planVersion,
      activeJob,
      copilotMessages,
      copilotProposal,
      updateOrderPriority,
      setRiderAvailability,
      updateRiderCapacity,
      triggerReplan,
      submitCopilotMessage,
      confirmCopilotProposal,
      cancelCopilotProposal,
      resetPrototype,
    }),
    [
      theme,
      setTheme,
      toggleTheme,
      scenario,
      setScenario,
      selectedStoreId,
      setSelectedStoreId,
      orders,
      riders,
      events,
      audit,
      planVersion,
      activeJob,
      copilotMessages,
      copilotProposal,
      updateOrderPriority,
      setRiderAvailability,
      updateRiderCapacity,
      triggerReplan,
      submitCopilotMessage,
      confirmCopilotProposal,
      cancelCopilotProposal,
      resetPrototype,
    ]
  );

  return <PrototypeContext.Provider value={value}>{children}</PrototypeContext.Provider>;
}

function riderLabel(rider: RiderResponse): string {
  const index = mockData.riders.populated.items.findIndex((item) => item.id === rider.id);
  return index >= 0 ? `Rider ${index + 1}` : `Rider ...${shortId(rider.id, 3)}`;
}

export function usePrototype(): PrototypeContextValue {
  const context = useContext(PrototypeContext);
  if (!context) {
    throw new Error("usePrototype must be used inside a PrototypeProvider");
  }
  return context;
}

export function PrototypeBoundary({ children }: { children: ReactNode }) {
  const context = useContext(PrototypeContext);
  if (context) {
    return <>{children}</>;
  }
  return <PrototypeProvider>{children}</PrototypeProvider>;
}
