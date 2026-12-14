"""Deterministic generation of synthetic simulator entities and schedule inputs."""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from dispatchiq_core.errors import DispatchIQError, DomainValidationError, OutOfBoundsLocation
from dispatchiq_core.events import EventEnvelope
from dispatchiq_core.geo import (
    point_to_h3,
    validate_geojson_coordinates,
    validate_point_in_bounds,
    validate_time_window,
)
from dispatchiq_core.models import (
    GeoPoint,
    Order,
    OrderItem,
    Rider,
    Store,
)

from dispatchiq_simulator.config import SimulatorConfig
from dispatchiq_simulator.events import build_order_created_events


class SimulatorGenerationError(DispatchIQError):
    """Raised when a requested deterministic simulation run is invalid."""

    code = "simulator_generation_error"


@dataclass(frozen=True)
class ScheduleInput:
    """Synthetic travel-time estimate supplied to later scheduling work."""

    order_id: UUID
    estimated_travel_time_s: int
    h3_zone: str


@dataclass(frozen=True)
class GeneratedScenario:
    """Immutable logical output of one configured simulator run."""

    run_id: UUID
    config_hash: str
    geography_fixture_sha256: str | None
    day: date
    seed: int
    scale: str
    stores: tuple[Store, ...]
    riders: tuple[Rider, ...]
    orders: tuple[Order, ...]
    schedule_inputs: tuple[ScheduleInput, ...]
    events: tuple[EventEnvelope, ...]


def _scaled_count(base: int, multiplier: float) -> int:
    return max(1, math.floor(base * multiplier + 0.5))


def _stable_namespace(
    config: SimulatorConfig,
    day: date,
    seed: int,
    scale: str,
    fixture_sha256: str | None,
) -> UUID:
    identity = f"{config.config_hash}:{fixture_sha256}:{day.isoformat()}:{seed}:{scale}"
    return uuid5(NAMESPACE_URL, f"dispatchiq-simulation:{identity}")


def _local_datetime(day: date, value: time, timezone: ZoneInfo) -> datetime:
    return datetime.combine(day, value, tzinfo=timezone)


def _fixture_points(
    config: SimulatorConfig,
) -> tuple[tuple[GeoPoint, ...], str | None]:
    fixture = config.geography.geography_fixture
    if fixture is None:
        return (), None
    path = Path(fixture)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[4] / path
    try:
        raw_document = path.read_bytes()
        document = json.loads(raw_document)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SimulatorGenerationError(
            f"Cannot read configured geography fixture {path}: {exc}"
        ) from exc
    if not isinstance(document, dict) or document.get("type") != "FeatureCollection":
        raise SimulatorGenerationError(
            f"Configured geography fixture {path} must be a GeoJSON FeatureCollection"
        )
    features = document.get("features")
    if not isinstance(features, list):
        raise SimulatorGenerationError(f"Configured geography fixture {path} has no feature list")

    points: list[GeoPoint] = []
    bounds = config.geography.bounds.to_core_bounds()
    for feature in features:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        geometry = feature.get("geometry")
        if not isinstance(properties, dict) or properties.get("role") != "node":
            continue
        if (
            not isinstance(geometry, dict)
            or geometry.get("type") != "Point"
            or "coordinates" not in geometry
        ):
            raise SimulatorGenerationError(
                f"Geography fixture node in {path} must have Point geometry"
            )
        try:
            point = validate_geojson_coordinates(geometry["coordinates"])
            validate_point_in_bounds(point, bounds)
        except (DomainValidationError, OutOfBoundsLocation) as exc:
            raise SimulatorGenerationError(
                f"Invalid geography fixture node in {path}: {exc}"
            ) from exc
        points.append(point)
    if not points:
        raise SimulatorGenerationError(
            f"Configured geography fixture {path} contains no node points"
        )
    return tuple(points), hashlib.sha256(raw_document).hexdigest()


def _random_point(
    rng: random.Random,
    config: SimulatorConfig,
    fixture_points: tuple[GeoPoint, ...],
) -> GeoPoint:
    if fixture_points:
        return rng.choice(fixture_points)
    bounds = config.geography.bounds
    point = GeoPoint(
        latitude=round(rng.uniform(bounds.min_latitude, bounds.max_latitude), 6),
        longitude=round(rng.uniform(bounds.min_longitude, bounds.max_longitude), 6),
    )
    validate_point_in_bounds(point, config.geography.bounds.to_core_bounds())
    return point


def _order_time_intervals(
    config: SimulatorConfig,
    day: date,
) -> tuple[list[tuple[datetime, int, float]], list[float]]:
    timezone = ZoneInfo(config.geography.timezone)
    midnight = datetime.combine(day, time.min)
    opening = datetime.combine(day, config.stores.opens_at)
    closing = datetime.combine(day, config.stores.closes_at) - timedelta(
        seconds=config.promise.ready_at_delay_max_s
    )
    if closing <= opening:
        raise SimulatorGenerationError(
            "store hours are too short for the configured ready-time delay"
        )

    is_friday = day.weekday() == 4
    in_ramadan = (
        config.weather_holiday.ramadan_window_start is not None
        and config.weather_holiday.ramadan_window_end is not None
        and config.weather_holiday.ramadan_window_start
        <= day
        <= config.weather_holiday.ramadan_window_end
    )
    intervals: list[tuple[datetime, int, float]] = []
    for hour, profile_weight in enumerate(config.demand.hourly_profile):
        interval_start = max(opening, midnight + timedelta(hours=hour))
        interval_end = min(closing, midnight + timedelta(hours=hour + 1))
        duration_s = int((interval_end - interval_start).total_seconds())
        if duration_s <= 0 or profile_weight <= 0:
            continue
        multiplier = 1.0
        if config.weather_holiday.enabled and hour >= 16:
            if is_friday:
                multiplier *= config.weather_holiday.friday_multiplier
            if in_ramadan:
                multiplier *= config.weather_holiday.ramadan_multiplier
        intervals.append(
            (interval_start.replace(tzinfo=timezone), duration_s, profile_weight * multiplier)
        )
    if not intervals:
        raise SimulatorGenerationError("demand profile has no weight during store opening hours")
    return intervals, [duration * weight for _, duration, weight in intervals]


def _sample_order_time(
    rng: random.Random,
    intervals: list[tuple[datetime, int, float]],
    weights: list[float],
) -> datetime:
    start, duration_s, _ = rng.choices(intervals, weights=weights, k=1)[0]
    return (start + timedelta(seconds=rng.randrange(duration_s))).astimezone(UTC)


def _make_items(
    rng: random.Random,
    config: SimulatorConfig,
    order_index: int,
) -> tuple[OrderItem, ...]:
    count = rng.randint(config.baskets.items_min, config.baskets.items_max)
    return tuple(
        OrderItem(
            sku=f"SYN-{((order_index * config.baskets.items_max + item_index) % 9999) + 1:04d}",
            name=f"Synthetic item {item_index + 1}",
            quantity=1,
            unit_weight_g=rng.randint(
                config.baskets.unit_weight_g_min,
                config.baskets.unit_weight_g_max,
            ),
        )
        for item_index in range(count)
    )


def generate_scenario(
    config: SimulatorConfig,
    day: date,
    *,
    seed: int | None = None,
    scale: str | None = None,
) -> GeneratedScenario:
    """Generate stores, riders, orders, schedule inputs, and typed events."""
    if isinstance(day, datetime) or not isinstance(day, date):
        raise SimulatorGenerationError("day must be a datetime.date, not a datetime")
    effective_seed = config.seed if seed is None else seed
    if (
        isinstance(effective_seed, bool)
        or not isinstance(effective_seed, int)
        or effective_seed < 0
    ):
        raise SimulatorGenerationError("seed must be a non-negative integer")
    effective_scale = config.default_scale if scale is None else scale
    if effective_scale not in config.scales:
        raise SimulatorGenerationError(
            f"unknown scale {effective_scale!r}; "
            f"configured scales: {', '.join(sorted(config.scales))}"
        )

    scale_config = config.scales[effective_scale]
    fixture_points, fixture_sha256 = _fixture_points(config)
    namespace = _stable_namespace(
        config,
        day,
        effective_seed,
        effective_scale,
        fixture_sha256,
    )
    rng_seed = int(
        hashlib.sha256(f"{namespace}:{config.config_hash}".encode()).hexdigest(),
        16,
    )
    rng = random.Random(rng_seed)
    timezone = ZoneInfo(config.geography.timezone)
    store_count = _scaled_count(config.stores.count, scale_config.store_multiplier)
    stores = tuple(
        Store(
            id=uuid5(namespace, f"store:{index}"),
            name=f"{config.stores.name_prefix} {index + 1}",
            location=_random_point(rng, config, fixture_points),
            opens_at=config.stores.opens_at,
            closes_at=config.stores.closes_at,
            prep_time_s=config.stores.prep_time_s,
            timezone=config.geography.timezone,
        )
        for index in range(store_count)
    )

    riders_per_store = _scaled_count(
        config.riders.count_per_store,
        scale_config.rider_multiplier,
    )
    status_items = tuple(sorted(config.riders.status_mix.items(), key=lambda item: item[0].value))
    riders_list: list[Rider] = []
    for store_index, store in enumerate(stores):
        for rider_index in range(riders_per_store):
            status = rng.choices(
                [item[0] for item in status_items],
                weights=[item[1] for item in status_items],
                k=1,
            )[0]
            riders_list.append(
                Rider(
                    id=uuid5(namespace, f"rider:{store_index}:{rider_index}"),
                    store_id=store.id,
                    vehicle_type=rng.choice(config.riders.vehicle_types),
                    capacity=config.riders.capacity,
                    shift_start=_local_datetime(
                        day, config.riders.shift_start, timezone
                    ).astimezone(UTC),
                    shift_end=_local_datetime(day, config.riders.shift_end, timezone).astimezone(
                        UTC
                    ),
                    status=status,
                    current_location=store.location,
                )
            )
    riders = tuple(riders_list)

    order_count = _scaled_count(
        config.demand.orders_per_day,
        scale_config.order_multiplier,
    )
    intervals, interval_weights = _order_time_intervals(config, day)
    schedule_inputs: list[ScheduleInput] = []
    orders_list: list[Order] = []
    for order_index in range(order_count):
        store = stores[rng.randrange(len(stores))]
        created_at = _sample_order_time(rng, intervals, interval_weights)
        ready_delay_s = rng.randint(
            config.promise.ready_at_delay_min_s,
            config.promise.ready_at_delay_max_s,
        )
        promise_window_s = rng.randint(
            config.promise.window_min_s,
            config.promise.window_max_s,
        )
        ready_at = created_at + timedelta(seconds=ready_delay_s)
        promised_by = created_at + timedelta(seconds=promise_window_s)
        items = _make_items(rng, config, order_index)
        order_id = uuid5(namespace, f"order:{order_index}")
        location = _random_point(rng, config, fixture_points)
        order = Order(
            id=order_id,
            store_id=store.id,
            customer_location=location,
            created_at=created_at,
            ready_at=ready_at,
            promised_by=promised_by,
            items=items,
            weight_g=sum(item.total_weight_g for item in items),
        )
        validate_time_window(created_at=order.created_at, promised_by=order.promised_by)
        local_hour = order.created_at.astimezone(timezone).hour
        travel_factor = config.travel_time.congestion_by_hour[local_hour]
        if config.weather_holiday.enabled:
            travel_factor *= config.travel_time.weather_factor
        estimated_s = max(
            1,
            round(
                config.travel_time.base_travel_time_s * travel_factor
                + rng.gauss(0.0, config.travel_time.noise_sigma_s)
            ),
        )
        schedule_inputs.append(
            ScheduleInput(
                order_id=order_id,
                estimated_travel_time_s=estimated_s,
                h3_zone=point_to_h3(
                    latitude=location.latitude,
                    longitude=location.longitude,
                    resolution=config.geography.h3_resolution,
                ),
            )
        )
        orders_list.append(order)

    orders = tuple(orders_list)
    events = build_order_created_events(orders, namespace)
    scenario = GeneratedScenario(
        run_id=namespace,
        config_hash=config.config_hash,
        geography_fixture_sha256=fixture_sha256,
        day=day,
        seed=effective_seed,
        scale=effective_scale,
        stores=stores,
        riders=riders,
        orders=orders,
        schedule_inputs=tuple(schedule_inputs),
        events=events,
    )
    return scenario


def scenario_to_dict(scenario: GeneratedScenario) -> dict[str, Any]:
    """Return a stable JSON-ready representation of one generated scenario."""
    return {
        "schema_version": 1,
        "run": {
            "run_id": str(scenario.run_id),
            "config_hash": scenario.config_hash,
            "geography_fixture_sha256": scenario.geography_fixture_sha256,
            "day": scenario.day.isoformat(),
            "seed": scenario.seed,
            "scale": scenario.scale,
        },
        "stores": [store.model_dump(mode="json") for store in scenario.stores],
        "riders": [rider.model_dump(mode="json") for rider in scenario.riders],
        "orders": [order.model_dump(mode="json") for order in scenario.orders],
        "schedule_inputs": [
            asdict(item) | {"order_id": str(item.order_id)} for item in scenario.schedule_inputs
        ],
        "events": [event.model_dump(mode="json") for event in scenario.events],
    }
