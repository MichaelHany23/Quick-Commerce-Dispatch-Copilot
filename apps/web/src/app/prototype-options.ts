import type { MockScenario } from "../api/mock-adapter";
import type { StoreOption } from "./prototype-types";

export const STORE_OPTIONS: StoreOption[] = [
  {
    id: "550e8400-e29b-41d4-a716-446655440000",
    name: "Nasr City Dark Store",
    area: "Nasr City",
    code: "DS-01",
  },
  {
    id: "550e8400-e29b-41d4-a716-446655440099",
    name: "Maadi Corniche Dark Store",
    area: "Maadi",
    code: "DS-02",
  },
];

export const SCENARIO_OPTIONS: { value: MockScenario; label: string }[] = [
  { value: "populated", label: "Populated" },
  { value: "empty", label: "Empty" },
  { value: "error", label: "Error" },
  { value: "loading", label: "Loading" },
  { value: "no_plan", label: "No Plan" },
  { value: "degraded", label: "Degraded Plan" },
  { value: "stale", label: "Stale Data" },
];

export const COPILOT_SUGGESTIONS = [
  "Mark Rider 2 unavailable for 30 minutes",
  "Raise priority for order 004",
  "Re-plan Nasr City now",
];

export const ROLE_LABELS = {
  viewer: "Viewer",
  dispatcher: "Dispatcher",
  admin: "Admin",
} as const;
