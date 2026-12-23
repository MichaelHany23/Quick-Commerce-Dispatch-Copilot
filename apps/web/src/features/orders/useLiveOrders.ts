import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import type { OrderResponse, UUID } from "../../api/types";

export const ORDERS_FETCH_PAGE_LIMIT = 200;
export const ORDERS_MAX_FETCH_PAGES = 10;

export async function fetchAllOrders(storeId?: UUID): Promise<OrderResponse[]> {
  const collected: OrderResponse[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | undefined;

  for (let page = 0; page < ORDERS_MAX_FETCH_PAGES; page += 1) {
    const response = await apiClient.listOrders({
      store_id: storeId,
      cursor,
      limit: ORDERS_FETCH_PAGE_LIMIT,
    });
    collected.push(...response.items);
    const nextCursor = response.next_cursor;
    if (!nextCursor || seenCursors.has(nextCursor)) break;
    seenCursors.add(nextCursor);
    cursor = nextCursor;
  }

  return collected;
}

export function ordersQueryKey(storeId?: UUID) {
  return ["orders", "live", storeId ?? "all"] as const;
}

export function useLiveOrders(storeId?: UUID) {
  return useQuery({
    queryKey: ordersQueryKey(storeId),
    queryFn: () => fetchAllOrders(storeId),
    staleTime: 15_000,
  });
}
