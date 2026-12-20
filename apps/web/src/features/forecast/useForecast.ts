import { useQuery } from "@tanstack/react-query";
import { usePrototype } from "../../app/PrototypeProvider";
import { mockApiClient } from "../../api/mock-adapter";

export function useForecastData() {
  const { scenario } = usePrototype();
  return useQuery({
    queryKey: ["forecast", scenario],
    queryFn: () => mockApiClient.getForecast(),
    staleTime: 30_000,
  });
}
