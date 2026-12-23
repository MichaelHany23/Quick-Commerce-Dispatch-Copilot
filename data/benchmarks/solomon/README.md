# Solomon VRPTW Benchmark Acquisition & Cost Convention (O02)

## Source & License Note

The classic **Solomon (1987) VRPTW** benchmark suite was introduced by Marius M. Solomon in:
- Solomon, M. M. (1987). *Algorithms for the Vehicle Routing and Scheduling Problems with Time Window Constraints*. Operations Research, 35(2), 254–265.

Public academic reference tables and instance files are hosted by SINTEF TOP (`https://www.sintef.no/projectweb/top/vrptw/solomon-benchmark/`) and CVRPLIB (`http://vrp.galgos.inf.puc-rio.br/`).

**Redistribution policy:** We do **not** commit third-party Solomon 100-customer raw files into git. Instead:
1. **CI smoke subset (`packages/optimizer/tests/test_solomon_smoke.py`):** Uses three small, self-contained, Solomon-structured synthetic instances (`C1-mini`, `R1-mini`, `RC1-mini`) covering Solomon's clustered (`C`), random (`R`), and mixed (`RC`) spatial and time-window classes. These run deterministically in `< 2s` in CI with zero network access.
2. **Full 100-customer Solomon runs (opt-in local only):** Download the 25/50/100-customer `.txt` instances locally into `data/benchmarks/generated/solomon/` (gitignored via `.gitignore`). Never commit downloaded files under `data/benchmarks/generated/`.

## Cost Convention & Comparison Tolerance

DispatchIQ maps VRPTW benchmark coordinates into integer-second travel-time matrices (`round(euclidean_distance * 10)` seconds) and evaluates using:

- `travel_time_weight = 1`
- `lateness_weight = 100`
- `unassigned_penalty = 100_000`
- `workload_imbalance_weight = 0` (disabled for pure distance/travel-time benchmark comparison)
- `time_limit_ms = 250` (CI smoke subset)

### Acceptance Tolerance
- Every candidate plan produced by `solve_vrptw` MUST pass `validate_dispatch_plan(problem, plan)` with zero hard-invariant violations.
- On the deterministic CI smoke subset (`C1-mini`, `R1-mini`, `RC1-mini`), `solve_vrptw` must assign all feasible orders (`unassigned_count == 0`, `lateness_s == 0`) and achieve `travel_time_s <= reference_travel_s * 1.10` (within 10% of the documented reference bound) and `<= nearest_available_rider` total travel time.
- Benchmark output records: `instance`, `configuration`, `objective`, `runtime_ms`, and `comparison_source`.
