# DispatchIQ Insight Analysis and Limitations Report (M06)

> **Synthetic-Data & Non-Causal Limitations:** All numbers in this report come from deterministic synthetic simulator runs inside explicit Cairo-like fixture bounds. No real order, rider, store, weather, or customer data is represented. Correlations, LightGBM gain / `pred_contrib=True` SHAP-style attributions, Friday/weather comparisons, placement candidates, and shift recommendations are observational associations on a small synthetic fixture, not causal effects, not statistical confidence intervals, and not evidence of real-world operational performance or savings. Validate any candidate action with controlled scenario replay before use.

## Reproduction & Traceability

Run from the repository root:

```bash
uv run python evals/run_insight_analysis.py --days 5 --seeds 1,2,3 --scale small --write-doc
```

| Metadata | Value |
| --- | --- |
| Task ID | `M06` |
| Git commit | `98545e6e276fb282c064e4bc3cf5aa6af2ad9373` |
| Simulator config hash | `57eed0f1df375969a5e67c8f432d7f639685aff18e2422521c9cea94d5ee0d85` |
| Simulator config version | 1 |
| Analysis hash (SHA-256) | `cd0a6a524f29d34fc6e5ab8ab887cc72e94ed6c98b8916c612f88cc79e346849` |
| Days | 5 |
| Seeds | 1, 2, 3 |
| Scale | `small` |
| Start day | `2026-12-01` |
| Generated at (UTC) | `2026-12-23T18:45:01.590617+00:00` |
| Report JSON | `insight_summary.json` (all report numbers are rendered from it) |

The analysis hash covers the deterministic computed payload (metadata, config, seeds, sample sizes, tables, and limitations); the wall-clock `generated_at_utc` field is excluded. Solver timing metrics are not included in the summary.

### Analysis & Benchmark Configuration

| Setting | Value |
| --- | --- |
| Replan interval (min) | 15 |
| Solver time limit (ms) | 3000 |
| OR-Tools first-solution strategy | `PATH_CHEAPEST_ARC` |
| OR-Tools local-search metaheuristic | `GREEDY_DESCENT` |
| Assumed speed (m/s) | 10 |
| Stability penalty | 120 |
| Min improvement threshold | 120 |
| Demand sensitivity multipliers | 0.80, 1.00, 1.20 |
| High weather factor | 1.50 |
| Demand forecast horizon (min) | 60 |
| Deficit ratio threshold | 1.25 |
| Attribution method | LightGBM pred_contrib=True (SHAP-style additive feature contributions) and LightGBM gain feature_importance plus Pearson correlation with test labels |
| Chronological split | Unique timestamps sorted ascending; first 60% train, next 20% calibration/holdout, last 20% test; no timestamp crosses a split boundary. |
| Order-record scope | All synthetic stores per scenario replayed with nearest_available_rider greedy for lateness, Friday, hourly, placement, and shift analysis. |
| Variant scope | Primary synthetic store per scenario for nearest_available_rider vs ortools_rolling batching/utilization and +/-20% demand sensitivity. |

### Sample Sizes

| Sample | Count |
| --- | --- |
| Scenario runs (days × seeds) | 15 |
| Days | 5 |
| Seeds | 3 |
| Stores per scenario | 3 |
| Greedy store-day replays | 45 |
| Friday scenario runs | 3 |
| Non-Friday scenario runs | 12 |
| Friday dates | 2026-12-04 |
| Order records | 900 |
| Assigned order sample | 804 |
| Late orders | 213 |
| Overall late-order rate (assigned) | 0.2649 |
| Average lateness (s) | 893.54 |
| P95 lateness (s) | 7093.75 |
| Unassigned orders | 96 |
| Unassigned order rate | 0.1067 |

## 1. Lateness Drivers & Feature Attribution

Greedy nearest_available_rider replay across all synthetic stores. actual_travel_time_s is planned delivery minus planned pickup seconds; was_late is planned_delivery_at > promised_by. Decision-time features use simulator estimated_travel_time_s and configured order/slack fields.

### LateRiskModel

- **Attribution method:** LightGBM pred_contrib=True (SHAP-style additive log-odds)
- **Top feature summary:** Highest gain feature: `cairo_hour` (gain share 0.467, mean |SHAP| 1.4676, Pearson r -0.518).

| Late-risk sample split | Rows |
| --- | --- |
| Total assigned samples | 804 |
| Train | 482 |
| Calibration | 162 |
| Test | 160 |
| Test late orders | 40 |
| Test late rate | 0.2500 |

| Test calibration metric | Value |
| --- | --- |
| Brier score | 0.1101 |
| ECE | 0.0556 |
| Chosen threshold | 0.1600 |
| Expected cost at threshold | 70.0000 |
| False-negative cost | 5.00 |
| False-positive cost | 1.00 |

| Feature | LightGBM gain | Gain share | Mean \|SHAP\| | Mean signed SHAP | Pearson r with late label | Finite n |
| --- | --- | --- | --- | --- | --- | --- |
| `cairo_hour` | 1144.5382 | 0.4674 | 1.467606 | -0.209811 | -0.5179 | 160 |
| `promised_slack_s` | 563.8019 | 0.2302 | 1.272316 | -0.192954 | -0.1613 | 160 |
| `base_travel_time_s` | 241.1478 | 0.0985 | 0.179265 | 0.014636 | -0.1737 | 160 |
| `dest_zone_code` | 133.0257 | 0.0543 | 0.147439 | -0.010615 | 0.0322 | 160 |
| `order_weight_g` | 124.9906 | 0.0510 | 0.236700 | 0.008321 | -0.0022 | 160 |
| `origin_zone_code` | 110.0495 | 0.0449 | 0.199732 | 0.032015 | -0.0384 | 160 |
| `cairo_day_of_week` | 56.5670 | 0.0231 | 0.053086 | -0.012161 | 0.0000 | 160 |
| `hour_sin` | 37.4753 | 0.0153 | 0.077850 | -0.008200 | 0.5402 | 160 |
| `hour_cos` | 23.3563 | 0.0095 | 0.025142 | 0.003987 | -0.0742 | 160 |
| `rider_active_orders` | 13.7496 | 0.0056 | 0.021940 | 0.004621 | 0.5044 | 160 |
| `is_friday` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 160 |
| `weather_factor` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 160 |

### LightGBMDemandForecaster (Point Head)

- **Attribution method:** LightGBM pred_contrib=True (SHAP-style additive score)
- **Top feature summary:** Highest gain feature: `hour_cos` (gain share 0.354, mean |SHAP| 0.0068, Pearson r -0.139).
- **Test MAE (orders per zone-bucket):** 0.3397

| Demand-forecaster sample split | Rows / values |
| --- | --- |
| Total rows | 2700 |
| Train | 1620 |
| Calibration holdout | 540 |
| Test | 540 |
| Source scenarios | 15 |
| Horizon (min) | 60 |

| Feature | LightGBM gain | Gain share | Mean \|SHAP\| | Mean signed SHAP | Pearson r with order count | Finite n |
| --- | --- | --- | --- | --- | --- | --- |
| `hour_cos` | 336.1202 | 0.3536 | 0.006819 | 0.001831 | -0.1387 | 540 |
| `rolling_mean_4` | 187.0239 | 0.1967 | 0.006121 | -0.000615 | 0.0801 | 504 |
| `hour_sin` | 181.1636 | 0.1906 | 0.007470 | -0.002853 | -0.0356 | 540 |
| `rolling_mean_16` | 134.6023 | 0.1416 | 0.007646 | -0.000437 | 0.0336 | 504 |
| `zone_code` | 56.0989 | 0.0590 | 0.002411 | 0.000975 | -0.1218 | 540 |
| `cairo_minute` | 44.3160 | 0.0466 | 0.005730 | 0.000226 | -0.0728 | 540 |
| `lag_4_buckets` | 5.2290 | 0.0055 | 0.001593 | -0.000297 | 0.0130 | 477 |
| `cairo_hour` | 2.6557 | 0.0028 | 0.001777 | 0.000762 | -0.0816 | 540 |
| `cairo_day_of_week` | 1.7012 | 0.0018 | 0.000514 | -0.000227 | 0.0000 | 540 |
| `lag_1_bucket` | 1.6957 | 0.0018 | 0.002139 | -0.000857 | 0.1131 | 504 |
| `horizon_minutes` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 540 |
| `is_friday` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 540 |
| `is_new_zone` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0121 | 540 |
| `is_ramadan` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 0 |
| `lag_672_buckets` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 0 |
| `lag_96_buckets` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 0 |
| `missing_lag_count` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0170 | 540 |
| `rolling_observed_count_16` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0119 | 540 |
| `weather_factor` | 0.0000 | 0.0000 | 0.000000 | 0.000000 | 0.0000 | 540 |

## 2. Batching & Rider Utilization

Primary synthetic store per scenario replayed on identical event logs and seeds for nearest_available_rider and ortools_rolling.

Metric definitions:

- **max_orders_per_route:** Largest number of newly assigned orders to one rider within one published plan cycle in a store-day replay.
- **multi_order_route_share:** Share of active rider-route buckets containing two or more newly assigned orders in the same published plan cycle.
- **orders_per_rider_hour:** Assigned orders divided by configured rider shift hours (O05 metric).
- **orders_per_route:** Newly assigned orders divided by active rider-route buckets, where a bucket is one rider receiving at least one newly assigned order in a published plan cycle.
- **rider_utilization:** Sum of published-plan objective travel_time_s divided by configured rider shift seconds, capped at 1.0 (O05 metric).

| Variant sample | nearest_available_rider | ortools_rolling |
| --- | --- | --- |
| Sample runs | 15 | 15 |
| Seed count | 3 | 3 |
| Total orders | 303 | 303 |
| Assigned orders | 267 | 230 |
| Unassigned orders (total) | 36 | 73 |
| Active rider-route buckets | 199 | 210 |
| Multi-order route buckets | 53 | 19 |
| Max orders per route | 3 | 3 |

| Metric | nearest_available_rider mean | nearest_available_rider min – max | nearest_available_rider range | ortools_rolling mean | ortools_rolling min – max | ortools_rolling range |
| --- | --- | --- | --- | --- | --- | --- |
| `late_order_rate` | 0.2454 | 0.1824 – 0.3036 | 0.1211 | 0.0061 | 0.0000 – 0.0182 | 0.0182 |
| `avg_lateness_s` | 975.6966 | 521.4143 – 1421.4099 | 899.9956 | 1.5086 | 0.0000 – 4.5257 | 4.5257 |
| `p95_lateness_s` | 5674.3200 | 3585.0500 – 8245.2300 | 4660.1800 | 4.2533 | 0.0000 – 12.7600 | 12.7600 |
| `unassigned_orders` | 2.4000 | 2.0000 – 2.6000 | 0.6000 | 4.8667 | 3.4000 – 6.2000 | 2.8000 |
| `rider_utilization` | 0.1061 | 0.0901 – 0.1268 | 0.0367 | 0.0437 | 0.0364 – 0.0494 | 0.0130 |
| `orders_per_rider_hour` | 0.4450 | 0.4300 – 0.4550 | 0.0250 | 0.3833 | 0.3600 – 0.4200 | 0.0600 |
| `orders_per_route` | 1.3483 | 1.2466 – 1.4007 | 0.1541 | 1.0990 | 1.0433 – 1.1711 | 0.1278 |
| `multi_order_route_share` | 0.2701 | 0.1720 – 0.3391 | 0.1670 | 0.0934 | 0.0433 – 0.1544 | 0.1111 |
| `max_orders_per_route` | 2.8667 | 2.8000 – 3.0000 | 0.2000 | 1.7333 | 1.4000 – 2.0000 | 0.6000 |
| `distance_per_order_m` | 8609.5189 | 7540.9832 – 10232.5906 | 2691.6074 | 4133.0019 | 3566.9619 – 4927.8902 | 1360.9283 |

Mean is over store-day replay runs; min/max/range are across per-seed means (see `insight_summary.json` for per-seed values and run sample sizes).

## 3. Friday & Weather Effects

### Cairo Friday vs. Non-Friday

Definition: Cairo local weekday == Friday (weekday 4) from order.created_at. Volume is orders per scenario run; late-order rate and lateness are computed over assigned order samples.

| Day group | Scenario runs | Orders | Orders/run | Assigned n | Late orders | Late rate | Avg lateness s | P95 lateness s | Unassigned rate |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Friday | 3 | 180 | 60.0000 | 161 | 41 | 0.2547 | 876.39 | 7114.00 | 0.1056 |
| Non-Friday | 12 | 720 | 60.0000 | 643 | 172 | 0.2675 | 897.84 | 6975.40 | 0.1069 |

### Weather Factor Sensitivity

Paired schedule-input sensitivity: identical simulated orders are re-evaluated by scaling simulator estimated travel time by high_weather_factor / normal_weather_factor; schedule proxy lateness is max(0, ready_at + estimated_travel_time_s - promised_by). Dispatch replay uses the deterministic in-memory travel provider and does not consume this weather factor.

| Weather level | weather_factor | Sample orders | Mean estimated travel s | P95 estimated travel s | Proxy late orders | Proxy late rate | Avg proxy lateness s | P95 proxy lateness s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Normal | 1.15 | 900 | 913.80 | 1272.25 | 87 | 0.0967 | 17.26 | 142.10 |
| High | 1.50 | 900 | 1191.93 | 1659.35 | 231 | 0.2567 | 77.03 | 492.10 |

## 4. Store/Rider Placement & Shift Recommendations

Hourly deficit flags use greedy all-store order lateness joined to rider shift coverage from the synthetic scenarios; recommendations are data-backed candidates to validate by scenario replay and are not causal estimates.

- **Deficit rule:** Deficit if orders > 0 and (available coverage is zero, or late rate exceeds the overall assigned-order late rate with demand share above available supply share, or orders per available rider-hour exceeds overall orders per available rider-hour by >= 1.25x).
- **Total store-run sample size:** 45
- **Total orders:** 900
- **Total assigned sample:** 804
- **Overall assigned-order late rate:** 0.2649
- **Scheduled rider slots (across all scenario runs):** 1800
- **Available rider slots (across all scenario runs):** 1510
- **Overall orders per available rider-hour slot:** 0.5960

### Cairo Hourly Demand, Lateness & Rider Coverage

| Cairo hour | Orders | Scenario run n | Store-run n | Assigned n | Late rate | P95 lateness s | Scheduled rider slots | Available rider slots | Avg available riders/store-hour | Orders/available rider-hour | Deficit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 00:00-01:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 01:00-02:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 02:00-03:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 03:00-04:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 04:00-05:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 05:00-06:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 06:00-07:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 07:00-08:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |
| 08:00-09:00 | 71 | 15 | 37 | 71 | 1.0000 | 12621.50 | 0 | 0 | 0.0000 | n/a | yes |
| 09:00-10:00 | 49 | 14 | 30 | 49 | 0.8367 | 10249.80 | 0 | 0 | 0.0000 | n/a | yes |
| 10:00-11:00 | 50 | 15 | 30 | 50 | 0.1400 | 233.25 | 180 | 151 | 3.3556 | 0.3311 | no |
| 11:00-12:00 | 56 | 15 | 31 | 56 | 0.1429 | 277.00 | 180 | 151 | 3.3556 | 0.3709 | no |
| 12:00-13:00 | 60 | 15 | 33 | 60 | 0.1333 | 217.90 | 180 | 151 | 3.3556 | 0.3974 | no |
| 13:00-14:00 | 60 | 15 | 31 | 60 | 0.0833 | 175.85 | 180 | 151 | 3.3556 | 0.3974 | no |
| 14:00-15:00 | 94 | 15 | 41 | 94 | 0.1596 | 349.45 | 180 | 151 | 3.3556 | 0.6225 | no |
| 15:00-16:00 | 84 | 15 | 40 | 84 | 0.2381 | 506.55 | 180 | 151 | 3.3556 | 0.5563 | no |
| 16:00-17:00 | 102 | 15 | 42 | 102 | 0.1569 | 208.70 | 180 | 151 | 3.3556 | 0.6755 | no |
| 17:00-18:00 | 94 | 15 | 39 | 94 | 0.1596 | 333.70 | 180 | 151 | 3.3556 | 0.6225 | no |
| 18:00-19:00 | 51 | 15 | 32 | 51 | 0.0784 | 291.50 | 180 | 151 | 3.3556 | 0.3377 | no |
| 19:00-20:00 | 46 | 15 | 28 | 33 | 0.0909 | 271.60 | 180 | 151 | 3.3556 | 0.3046 | no |
| 20:00-21:00 | 33 | 13 | 24 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | yes |
| 21:00-22:00 | 25 | 13 | 19 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | yes |
| 22:00-23:00 | 25 | 13 | 22 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | yes |
| 23:00-24:00 | 0 | 0 | 0 | 0 | n/a | n/a | 0 | 0 | 0.0000 | n/a | no |

### Peak-Hour Deficit Windows

| Cairo hour | Orders | Scenario run n | Assigned n | Late rate | P95 lateness s | Avg available riders/store-hour | Orders/available rider-hour |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 08:00-09:00 | 71 | 15 | 71 | 1.0000 | 12621.50 | 0.0000 | n/a |
| 09:00-10:00 | 49 | 14 | 49 | 0.8367 | 10249.80 | 0.0000 | n/a |
| 20:00-21:00 | 33 | 13 | 0 | n/a | n/a | 0.0000 | n/a |
| 21:00-22:00 | 25 | 13 | 0 | n/a | n/a | 0.0000 | n/a |
| 22:00-23:00 | 25 | 13 | 0 | n/a | n/a | 0.0000 | n/a |

### Synthetic Store Performance (Greedy Replay)

| Store | Scenario run n | Orders | Assigned n | Late orders | Late rate | Avg lateness s | P95 lateness s | Unassigned |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Synthetic Cairo Store 1 (`10071221-0605-5b2a-924c-bc4dc06e219f`) | 1 | 19 | 18 | 2 | 0.1111 | 312.72 | 867.45 | 1 |
| Synthetic Cairo Store 1 (`fca921bc-eb84-583a-9528-ef92d0cd4b62`) | 1 | 19 | 15 | 3 | 0.2000 | 490.73 | 3260.30 | 4 |
| Synthetic Cairo Store 1 (`9cefda54-6307-53bd-9312-67141f6640c1`) | 1 | 19 | 17 | 5 | 0.2941 | 1205.47 | 7592.80 | 2 |
| Synthetic Cairo Store 1 (`f85f827a-c984-5d49-b608-7db2a6d05773`) | 1 | 23 | 20 | 6 | 0.3000 | 1500.90 | 8637.40 | 3 |
| Synthetic Cairo Store 1 (`1cfcc244-2666-53f5-86c1-8bc2a43c6272`) | 1 | 18 | 16 | 2 | 0.1250 | 362.94 | 1566.75 | 2 |
| Synthetic Cairo Store 1 (`94ea8281-c218-592c-963a-128e664694ea`) | 1 | 25 | 20 | 7 | 0.3500 | 1489.05 | 7678.60 | 5 |
| Synthetic Cairo Store 1 (`413fd7dd-37af-5bf1-833c-6ccc43ce7bd2`) | 1 | 19 | 16 | 4 | 0.2500 | 1333.19 | 8306.75 | 3 |
| Synthetic Cairo Store 1 (`f41dbc95-3de9-577e-9cfa-42474d2b1086`) | 1 | 23 | 23 | 8 | 0.3478 | 231.65 | 665.30 | 0 |
| Synthetic Cairo Store 1 (`052cd0cf-1ff0-55d4-8087-ad1c61dc52a9`) | 1 | 21 | 16 | 6 | 0.3750 | 1815.31 | 7970.00 | 5 |
| Synthetic Cairo Store 1 (`3ee422ac-1a51-52d6-a03d-f47befef80ba`) | 1 | 17 | 13 | 5 | 0.3846 | 67.31 | 295.60 | 4 |
| Synthetic Cairo Store 1 (`e75e0e0d-1a44-52d9-9d3e-e9a205d5f472`) | 1 | 20 | 19 | 4 | 0.2105 | 1336.53 | 11709.50 | 1 |
| Synthetic Cairo Store 1 (`94a799e5-2f7d-579d-8004-06c1a8fa5fe8`) | 1 | 20 | 19 | 6 | 0.3158 | 1258.11 | 11489.80 | 1 |
| Synthetic Cairo Store 1 (`21557d14-9b9c-544e-a6e6-658948e7fd51`) | 1 | 21 | 19 | 8 | 0.4211 | 1707.21 | 7856.20 | 2 |
| Synthetic Cairo Store 1 (`583c3a17-3596-5ce8-9513-6c6c22e9e650`) | 1 | 21 | 18 | 2 | 0.1111 | 185.22 | 723.40 | 3 |
| Synthetic Cairo Store 1 (`a6031e62-8fcd-504e-870c-9bb9af3f83f9`) | 1 | 18 | 18 | 7 | 0.3889 | 1339.11 | 6494.95 | 0 |
| Synthetic Cairo Store 2 (`8c6fdba2-5227-56a5-940b-ce13d6310132`) | 1 | 22 | 19 | 8 | 0.4211 | 1311.26 | 5757.90 | 3 |
| Synthetic Cairo Store 2 (`d066ac6a-016f-556f-8fd7-ef6a9f241de7`) | 1 | 17 | 15 | 5 | 0.3333 | 734.53 | 4993.80 | 2 |
| Synthetic Cairo Store 2 (`5a5e3959-9947-59ee-8f7b-39aef1513b22`) | 1 | 20 | 14 | 2 | 0.1429 | 2441.14 | 16593.00 | 6 |
| Synthetic Cairo Store 2 (`0a83933f-6721-5c92-be0c-753ae32665d0`) | 1 | 14 | 12 | 5 | 0.4167 | 3479.25 | 10007.85 | 2 |
| Synthetic Cairo Store 2 (`a31538bb-503e-502f-b1d9-c2330beeb800`) | 1 | 20 | 19 | 5 | 0.2632 | 725.16 | 5374.80 | 1 |
| Synthetic Cairo Store 2 (`38d2ad45-f9c2-53b0-aa0e-6f2dd1b50c28`) | 1 | 19 | 17 | 9 | 0.5294 | 2269.53 | 8721.20 | 2 |
| Synthetic Cairo Store 2 (`09c9e0ff-404b-53b2-8ed5-bea27c2eb5c8`) | 1 | 21 | 21 | 4 | 0.1905 | 553.33 | 3609.00 | 0 |
| Synthetic Cairo Store 2 (`ba9fd272-6d44-5cc4-ac8b-a0ed2dd05598`) | 1 | 16 | 15 | 2 | 0.1333 | 501.40 | 3057.50 | 1 |
| Synthetic Cairo Store 2 (`e8cc904b-510c-5e05-8dd0-3b7a9c94611b`) | 1 | 27 | 23 | 4 | 0.1739 | 400.22 | 3643.20 | 4 |
| Synthetic Cairo Store 2 (`349e79e7-6383-57a1-b8e8-07ff4debf95f`) | 1 | 20 | 17 | 6 | 0.3529 | 1532.24 | 7431.80 | 3 |
| Synthetic Cairo Store 2 (`dafea2e0-1c42-5490-a921-5aedabb86e11`) | 1 | 19 | 18 | 7 | 0.3889 | 1198.11 | 6449.90 | 1 |
| Synthetic Cairo Store 2 (`7e44a121-2f7a-51d1-ba49-f1335d9e7977`) | 1 | 23 | 20 | 2 | 0.1000 | 496.90 | 4051.00 | 3 |
| Synthetic Cairo Store 2 (`857f53f0-f5be-534a-939d-2a25f9fe2371`) | 1 | 15 | 13 | 3 | 0.2308 | 885.46 | 4273.60 | 2 |
| Synthetic Cairo Store 2 (`168dea41-0cff-50cf-8cd1-1e5df425992c`) | 1 | 18 | 16 | 5 | 0.3125 | 103.56 | 460.75 | 2 |
| Synthetic Cairo Store 2 (`c6183f8c-56d3-5fb0-b445-93f2f5c0726c`) | 1 | 25 | 21 | 5 | 0.2381 | 38.43 | 216.00 | 4 |
| Synthetic Cairo Store 3 (`fd3f7dd3-1b5e-5d33-b0bf-06773f376018`) | 1 | 19 | 18 | 3 | 0.1667 | 21.67 | 76.10 | 1 |
| Synthetic Cairo Store 3 (`9f06f9f1-7e88-5451-9bc4-44b009fe4001`) | 1 | 24 | 24 | 9 | 0.3750 | 855.00 | 6078.85 | 0 |
| Synthetic Cairo Store 3 (`0ba96a4b-706d-5068-9e0c-c38c75d20497`) | 1 | 21 | 20 | 5 | 0.2500 | 559.40 | 3344.90 | 1 |
| Synthetic Cairo Store 3 (`84ee687e-5f0c-5c8f-a895-e8d1d2aeb03b`) | 1 | 23 | 21 | 4 | 0.1905 | 879.10 | 5502.00 | 2 |
| Synthetic Cairo Store 3 (`a494d5a7-6fb4-5a6d-87ec-f55bb0da7359`) | 1 | 22 | 20 | 7 | 0.3500 | 737.80 | 1349.30 | 2 |
| Synthetic Cairo Store 3 (`8db3e55a-ae26-59c2-a854-3370491c3294`) | 1 | 16 | 15 | 3 | 0.2000 | 817.60 | 3821.30 | 1 |
| Synthetic Cairo Store 3 (`474d0f13-a755-548e-862a-a22a016872d4`) | 1 | 20 | 18 | 3 | 0.1667 | 413.50 | 1294.20 | 2 |
| Synthetic Cairo Store 3 (`f9778919-7b0b-5186-8c30-4887c534a42a`) | 1 | 21 | 19 | 5 | 0.2632 | 470.00 | 4169.50 | 2 |
| Synthetic Cairo Store 3 (`23ea2480-779d-5229-9819-7c53ddf0a48e`) | 1 | 12 | 9 | 3 | 0.3333 | 893.33 | 4553.60 | 3 |
| Synthetic Cairo Store 3 (`4014633e-eca3-5af2-886f-d59da5cbe1c9`) | 1 | 23 | 22 | 5 | 0.2273 | 625.64 | 4202.05 | 1 |
| Synthetic Cairo Store 3 (`db124a3a-1b0c-5937-a658-b7200663ae1f`) | 1 | 21 | 20 | 3 | 0.1500 | 955.05 | 8968.75 | 1 |
| Synthetic Cairo Store 3 (`5ac31ce8-d1ac-531a-8db2-246d45c5ba50`) | 1 | 17 | 13 | 3 | 0.2308 | 39.08 | 225.60 | 4 |
| Synthetic Cairo Store 3 (`43d08f93-a9ab-518c-a04c-1abb9f132738`) | 1 | 24 | 20 | 5 | 0.2500 | 956.50 | 5207.35 | 4 |
| Synthetic Cairo Store 3 (`63e07b38-9c9e-5d1e-870b-1746cb04c615`) | 1 | 21 | 21 | 5 | 0.2381 | 1078.33 | 5445.00 | 0 |
| Synthetic Cairo Store 3 (`8e0e295c-9425-5c6d-97e3-49157b9f0a14`) | 1 | 17 | 17 | 3 | 0.1765 | 725.47 | 2502.60 | 0 |

### Top Demand Zones (H3 Resolution 8)

| Zone ID | Orders | Order share | Current synthetic store in zone |
| --- | --- | --- | --- |
| `883e628e63fffff` | 327 | 0.3633 | yes |
| `883e628c51fffff` | 301 | 0.3344 | yes |
| `883e628f07fffff` | 272 | 0.3022 | yes |

### Data-Backed Candidate Recommendations

- Cairo 08:00-09:00: 71 orders observed across 15 scenario runs (71 assigned sample); late rate 100.0%, avg available riders/store-hour 0.00, no available rider coverage. Evaluate adding/extending rider coverage in this deficit window.
- Cairo 09:00-10:00: 49 orders observed across 14 scenario runs (49 assigned sample); late rate 83.7%, avg available riders/store-hour 0.00, no available rider coverage. Evaluate adding/extending rider coverage in this deficit window.
- Cairo 20:00-21:00: 33 orders observed across 13 scenario runs (0 assigned sample); late rate n/a, avg available riders/store-hour 0.00, no available rider coverage. Evaluate adding/extending rider coverage in this deficit window.
- Cairo 21:00-22:00: 25 orders observed across 13 scenario runs (0 assigned sample); late rate n/a, avg available riders/store-hour 0.00, no available rider coverage. Evaluate adding/extending rider coverage in this deficit window.
- Shift reallocation candidate: move rider-hours from surplus Cairo 19:00-20:00 (supply share 10.0% vs demand share 5.1%, n=46 orders) toward deficit Cairo 08:00-09:00 (demand share 7.9% vs supply share 0.0%, n=71 orders); demand-proportional target is 3.2 scheduled riders/store-hour vs 0.0 observed, a 3.2 rider-hour structural shortfall per store-hour. Validate with fixture replay before use.
- Store placement candidate: H3 zone `883e628e63fffff` has the largest sampled demand (327 orders, 36.3% of 900 sampled orders) and a current synthetic store already falls in this zone. Treat as a scenario-replay hypothesis, not a causal saving.

## 5. ±20% Demand Sensitivity

Primary store per scenario (identical O05-style replay scope) at 0.8x, 1.0x, and 1.2x configured demand orders/day using identical simulator seeds; 1.0x reuses the base sensitivity runs.

mean is over per-run values; min/max/range are across per-seed means; by_seed lists each seed mean and its run sample size.

| Demand multiplier | Config hash | Orders/day config | Scenario orders/run | Scenario runs |
| --- | --- | --- | --- | --- |
| 0.80x | `5d637165bbfbc357e9d19961833635be5ed315a71461e697d1c2b632ebc42360` | 48 | 48 | 15 |
| 1.00x | `57eed0f1df375969a5e67c8f432d7f639685aff18e2422521c9cea94d5ee0d85` | 60 | 60 | 15 |
| 1.20x | `d9aeda4fb690cfbab84be8765461adc6a4ce1b4919c68e8ff7aa85e21d33988d` | 72 | 72 | 15 |

| Demand multiplier | Variant | Metric | Mean | Min | Max | Range | By seed (mean, n) | Runs |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0.80x | nearest_available_rider | `late_order_rate` | 0.2207 | 0.1817 | 0.2736 | 0.0919 | 1: 0.1817 (n=5); 2: 0.2736 (n=5); 3: 0.2067 (n=5) | 15 |
| 0.80x | nearest_available_rider | `avg_lateness_s` | 1168.8662 | 924.5895 | 1631.2152 | 706.6258 | 1: 924.5895 (n=5); 2: 1631.2152 (n=5); 3: 950.7939 (n=5) | 15 |
| 0.80x | nearest_available_rider | `p95_lateness_s` | 5796.9167 | 3617.1300 | 8576.2500 | 4959.1200 | 1: 5197.3700 (n=5); 2: 8576.2500 (n=5); 3: 3617.1300 (n=5) | 15 |
| 0.80x | nearest_available_rider | `unassigned_orders` | 2.0000 | 1.0000 | 2.8000 | 1.8000 | 1: 2.8000 (n=5); 2: 2.2000 (n=5); 3: 1.0000 (n=5) | 15 |
| 0.80x | nearest_available_rider | `rider_utilization` | 0.0851 | 0.0803 | 0.0884 | 0.0081 | 1: 0.0884 (n=5); 2: 0.0865 (n=5); 3: 0.0803 (n=5) | 15 |
| 0.80x | nearest_available_rider | `orders_per_rider_hour` | 0.3667 | 0.3500 | 0.3850 | 0.0350 | 1: 0.3850 (n=5); 2: 0.3650 (n=5); 3: 0.3500 (n=5) | 15 |
| 0.80x | ortools_rolling | `late_order_rate` | 0.0117 | 0.0000 | 0.0259 | 0.0259 | 1: 0.0259 (n=5); 2: 0.0091 (n=5); 3: 0.0000 (n=5) | 15 |
| 0.80x | ortools_rolling | `avg_lateness_s` | 1.1314 | 0.0000 | 3.1165 | 3.1165 | 1: 3.1165 (n=5); 2: 0.2778 (n=5); 3: 0.0000 (n=5) | 15 |
| 0.80x | ortools_rolling | `p95_lateness_s` | 5.5600 | 0.0000 | 15.9300 | 15.9300 | 1: 15.9300 (n=5); 2: 0.7500 (n=5); 3: 0.0000 (n=5) | 15 |
| 0.80x | ortools_rolling | `unassigned_orders` | 3.7333 | 2.6000 | 4.8000 | 2.2000 | 1: 3.8000 (n=5); 2: 4.8000 (n=5); 3: 2.6000 (n=5) | 15 |
| 0.80x | ortools_rolling | `rider_utilization` | 0.0366 | 0.0336 | 0.0417 | 0.0081 | 1: 0.0417 (n=5); 2: 0.0343 (n=5); 3: 0.0336 (n=5) | 15 |
| 0.80x | ortools_rolling | `orders_per_rider_hour` | 0.3233 | 0.3000 | 0.3600 | 0.0600 | 1: 0.3600 (n=5); 2: 0.3000 (n=5); 3: 0.3100 (n=5) | 15 |
| 1.00x | nearest_available_rider | `late_order_rate` | 0.2454 | 0.1824 | 0.3036 | 0.1211 | 1: 0.2503 (n=5); 2: 0.1824 (n=5); 3: 0.3036 (n=5) | 15 |
| 1.00x | nearest_available_rider | `avg_lateness_s` | 975.6966 | 521.4143 | 1421.4099 | 899.9956 | 1: 984.2656 (n=5); 2: 521.4143 (n=5); 3: 1421.4099 (n=5) | 15 |
| 1.00x | nearest_available_rider | `p95_lateness_s` | 5674.3200 | 3585.0500 | 8245.2300 | 4660.1800 | 1: 5192.6800 (n=5); 2: 3585.0500 (n=5); 3: 8245.2300 (n=5) | 15 |
| 1.00x | nearest_available_rider | `unassigned_orders` | 2.4000 | 2.0000 | 2.6000 | 0.6000 | 1: 2.6000 (n=5); 2: 2.0000 (n=5); 3: 2.6000 (n=5) | 15 |
| 1.00x | nearest_available_rider | `rider_utilization` | 0.1061 | 0.0901 | 0.1268 | 0.0367 | 1: 0.0901 (n=5); 2: 0.1015 (n=5); 3: 0.1268 (n=5) | 15 |
| 1.00x | nearest_available_rider | `orders_per_rider_hour` | 0.4450 | 0.4300 | 0.4550 | 0.0250 | 1: 0.4300 (n=5); 2: 0.4550 (n=5); 3: 0.4500 (n=5) | 15 |
| 1.00x | ortools_rolling | `late_order_rate` | 0.0061 | 0.0000 | 0.0182 | 0.0182 | 1: 0.0000 (n=5); 2: 0.0182 (n=5); 3: 0.0000 (n=5) | 15 |
| 1.00x | ortools_rolling | `avg_lateness_s` | 1.5086 | 0.0000 | 4.5257 | 4.5257 | 1: 0.0000 (n=5); 2: 4.5257 (n=5); 3: 0.0000 (n=5) | 15 |
| 1.00x | ortools_rolling | `p95_lateness_s` | 4.2533 | 0.0000 | 12.7600 | 12.7600 | 1: 0.0000 (n=5); 2: 12.7600 (n=5); 3: 0.0000 (n=5) | 15 |
| 1.00x | ortools_rolling | `unassigned_orders` | 4.8667 | 3.4000 | 6.2000 | 2.8000 | 1: 5.0000 (n=5); 2: 3.4000 (n=5); 3: 6.2000 (n=5) | 15 |
| 1.00x | ortools_rolling | `rider_utilization` | 0.0437 | 0.0364 | 0.0494 | 0.0130 | 1: 0.0364 (n=5); 2: 0.0453 (n=5); 3: 0.0494 (n=5) | 15 |
| 1.00x | ortools_rolling | `orders_per_rider_hour` | 0.3833 | 0.3600 | 0.4200 | 0.0600 | 1: 0.3700 (n=5); 2: 0.4200 (n=5); 3: 0.3600 (n=5) | 15 |
| 1.20x | nearest_available_rider | `late_order_rate` | 0.2524 | 0.2276 | 0.3012 | 0.0736 | 1: 0.2283 (n=5); 2: 0.2276 (n=5); 3: 0.3012 (n=5) | 15 |
| 1.20x | nearest_available_rider | `avg_lateness_s` | 754.9347 | 648.9092 | 926.1898 | 277.2806 | 1: 648.9092 (n=5); 2: 689.7051 (n=5); 3: 926.1898 (n=5) | 15 |
| 1.20x | nearest_available_rider | `p95_lateness_s` | 4808.8567 | 4570.2800 | 5089.9500 | 519.6700 | 1: 5089.9500 (n=5); 2: 4570.2800 (n=5); 3: 4766.3400 (n=5) | 15 |
| 1.20x | nearest_available_rider | `unassigned_orders` | 2.1333 | 1.6000 | 2.8000 | 1.2000 | 1: 2.8000 (n=5); 2: 1.6000 (n=5); 3: 2.0000 (n=5) | 15 |
| 1.20x | nearest_available_rider | `rider_utilization` | 0.1193 | 0.1143 | 0.1272 | 0.0129 | 1: 0.1272 (n=5); 2: 0.1143 (n=5); 3: 0.1163 (n=5) | 15 |
| 1.20x | nearest_available_rider | `orders_per_rider_hour` | 0.4733 | 0.4650 | 0.4850 | 0.0200 | 1: 0.4850 (n=5); 2: 0.4650 (n=5); 3: 0.4700 (n=5) | 15 |
| 1.20x | ortools_rolling | `late_order_rate` | 0.0098 | 0.0000 | 0.0182 | 0.0182 | 1: 0.0182 (n=5); 2: 0.0000 (n=5); 3: 0.0111 (n=5) | 15 |
| 1.20x | ortools_rolling | `avg_lateness_s` | 0.6648 | 0.0000 | 1.0713 | 1.0713 | 1: 1.0713 (n=5); 2: 0.0000 (n=5); 3: 0.9231 (n=5) | 15 |
| 1.20x | ortools_rolling | `p95_lateness_s` | 2.9367 | 0.0000 | 4.8000 | 4.8000 | 1: 4.0100 (n=5); 2: 0.0000 (n=5); 3: 4.8000 (n=5) | 15 |
| 1.20x | ortools_rolling | `unassigned_orders` | 4.1333 | 4.0000 | 4.4000 | 0.4000 | 1: 4.4000 (n=5); 2: 4.0000 (n=5); 3: 4.0000 (n=5) | 15 |
| 1.20x | ortools_rolling | `rider_utilization` | 0.0523 | 0.0489 | 0.0574 | 0.0084 | 1: 0.0574 (n=5); 2: 0.0506 (n=5); 3: 0.0489 (n=5) | 15 |
| 1.20x | ortools_rolling | `orders_per_rider_hour` | 0.4233 | 0.4050 | 0.4450 | 0.0400 | 1: 0.4450 (n=5); 2: 0.4050 (n=5); 3: 0.4200 (n=5) | 15 |

## 6. Limitations & Non-Causal Interpretation

- All results are synthetic simulator evidence generated inside explicit Cairo-like fixture bounds; no real orders, riders, stores, weather, or customer data are represented, and results are not evidence of real operational performance.
- All correlations, feature attributions, Friday/weather comparisons, placement candidates, and shift recommendations are observational associations on synthetic replays. LightGBM gain and pred_contrib=True (SHAP-style) values explain model behavior on this fixture and do not establish causal effects or real-world savings.
- Fixture size is small: 15 scenario runs across 5 day(s) and 3 seed(s), with 900 total order records, 3 Friday run(s), and 12 non-Friday run(s). Reported min/max/range values are spreads across seed means, not confidence intervals or hypothesis tests, and the limited number of simulated Friday dates constrains Friday inference.
- Weather sensitivity is a paired deterministic schedule-input sensitivity scaling simulator estimated travel time by high_weather_factor / normal_weather_factor (schedule proxy lateness = max(0, ready_at + estimated_travel_time_s - promised_by)). The deterministic in-memory travel provider used by dispatch replay does not consume weather_factor, so weather findings are not re-solved dispatch lateness outcomes.
- Demand forecast attribution fits LightGBMDemandForecaster on synthetic scenario histories with a 60-minute horizon; long lags such as 96 and 672 buckets may be missing and are preserved as NaN, and per-zone bucket sample sizes are small.
- Batching, rider utilization, and +/-20% demand sensitivity compare the primary synthetic store per scenario (nearest_available_rider vs ortools_rolling). Order records used for Friday effects and placement/shift windows come from greedy nearest_available_rider replays across all synthetic stores.
- Placement and shift recommendations are data-backed hypotheses derived from sampled synthetic demand shares, order lateness, and configured shift coverage; they must be validated with controlled scenario replay and are not causal estimates or real staffing advice.
- The ortools_rolling variant is run with fixed OR-Tools options (first_solution_strategy=PATH_CHEAPEST_ARC, local_search_metaheuristic=GREEDY_DESCENT, time_limit_ms=3000) so solver runs converge to a deterministic local optimum instead of varying with wall-clock cutoffs. This differs from the O05 default GUIDED_LOCAL_SEARCH setting; wall-clock timing metrics are excluded from the reproducible summary and analysis hash, and no solve-latency or production-performance claim is made.

---

Generated directly from `insight_summary.json`; do not hand-edit report numbers. Re-run the reproduction command above to regenerate both artifacts.
