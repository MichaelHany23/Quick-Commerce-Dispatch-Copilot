import { useQuery } from "@tanstack/react-query";
import { apiClient } from "../../api/client";
import type { RiderResponse, UUID } from "../../api/types";

export const RIDERS_FETCH_PAGE_LIMIT = 200;
export const RIDERS_MAX_FETCH_PAGES = 10;

export async function fetchAllRiders(storeId?: UUID): Promise<RiderResponse[]> {
  const collected: RiderResponse[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | undefined;

  for (let page = 0; page < RIDERS_MAX_FETCH_PAGES; page += 1) {
    const response = await apiClient.listRiders({
      store_id: storeId,
      cursor,
      limit: RIDERS_FETCH_PAGE_LIMIT,
    });
    collected.push(...response.items);
    const nextCursor = response.next_cursor;
    if (!nextCursor || seenCursors.has(nextCursor)) break;
    seenCursors.add(nextCursor);
    cursor = nextCursor;
  }

  return collected;
}

export function ridersQueryKey(storeId?: UUID) {
  return ["riders", "live", storeId ?? "all"] as const;
}

export function useLiveRiders(storeId?: UUID) {
  return useQuery({
    queryKey: ridersQueryKey(storeId),
    queryFn: () => fetchAllRiders(storeId),
    staleTime: 15_000,
  });
}
