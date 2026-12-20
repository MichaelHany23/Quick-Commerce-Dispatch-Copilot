import { usePrototype } from "../../app/PrototypeProvider";

export function useRiders() {
  const { riders, scenario, setScenario } = usePrototype();
  const isLoading = scenario === "loading";
  const isError = scenario === "error";
  const visibleRiders = scenario === "empty" ? [] : riders;

  return {
    riders: visibleRiders,
    isLoading,
    isError,
    isEmptyScenario: scenario === "empty",
    retry: () => setScenario("populated"),
  };
}
