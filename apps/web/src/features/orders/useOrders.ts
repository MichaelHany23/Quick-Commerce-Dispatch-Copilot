import { usePrototype } from "../../app/PrototypeProvider";
import type { OrderResponse, OrderStatus } from "../../api/types";

export type OrderStatusFilter = "all" | OrderStatus;
export type OrderPriorityFilter = "all" | "high" | "standard";

export interface OrderFilters {
  query: string;
  status: OrderStatusFilter;
  priority: OrderPriorityFilter;
}

export function filterOrders(orders: OrderResponse[], filters: OrderFilters): OrderResponse[] {
  const query = filters.query.trim().toLowerCase();
  return orders.filter((order) => {
    if (filters.status !== "all" && order.status !== filters.status) return false;
    if (filters.priority === "high" && order.priority < 3) return false;
    if (filters.priority === "standard" && order.priority >= 3) return false;
    if (!query) return true;
    const haystack = [
      order.id,
      order.status,
      `priority ${order.priority}`,
      order.items.map((item) => item.name).join(" "),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
}

export function useOrders() {
  const { orders, scenario, setScenario } = usePrototype();
  const isLoading = scenario === "loading";
  const isError = scenario === "error";
  const visibleOrders = scenario === "empty" ? [] : orders;

  return {
    orders: visibleOrders,
    isLoading,
    isError,
    isEmptyScenario: scenario === "empty",
    retry: () => setScenario("populated"),
  };
}
