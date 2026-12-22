"""Unit tests for M01 leakage-safe bucket aggregation and demand feature contracts."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderAcceptedPayload,
    OrderCreatedPayload,
)
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_core.models import ActorRef, ActorType, GeoPoint, OrderItem
from dispatchiq_forecasting.features import (
    BUCKET_DELTA,
    BUCKET_MINUTES,
    BUCKET_SECONDS,
    FEATURE_SCHEMA_VERSION,
    CalendarWeatherContext,
    ZoneBucketObservation,
    aggregate_order_events_to_buckets,
    align_bucket_start_utc,
    build_feature_row,
)

ZONE_A = point_to_h3(30.0444, 31.2357, resolution=H3_RESOLUTION)
ZONE_B = point_to_h3(30.0626, 31.2497, resolution=H3_RESOLUTION)
STORE_ID = UUID("11111111-1111-1111-1111-111111111111")


def _make_order_created_event(
    *,
    index: int,
    occurred_at: datetime,
    latitude: float = 30.0444,
    longitude: float = 31.2357,
    weight_g: int = 1200,
) -> EventEnvelope:
    event_id = UUID(int=10_000 + index)
    order_id = UUID(int=20_000 + index)
    payload = OrderCreatedPayload(
        order_id=order_id,
        store_id=STORE_ID,
        customer_location=GeoPoint(latitude=latitude, longitude=longitude),
        created_at=occurred_at,
        ready_at=occurred_at + timedelta(minutes=5),
        promised_by=occurred_at + timedelta(minutes=30),
        items=(
            OrderItem(
                sku="SKU-1",
                name="Water Bottle",
                quantity=1,
                unit_weight_g=weight_g,
            ),
        ),
        weight_g=weight_g,
        priority=1,
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order_id,
        occurred_at=occurred_at,
        received_at=occurred_at,
        idempotency_key=f"sim-order-created-{index}",
        actor=ActorRef(type=ActorType.SIMULATOR, id="test-sim"),
        payload=payload.model_dump(mode="json"),
    )


def test_align_bucket_start_utc_floors_and_rejects_naive() -> None:
    assert BUCKET_MINUTES == 15
    assert BUCKET_SECONDS == 900

    plus_two = timezone(timedelta(hours=2))
    ts = datetime(2026, 12, 13, 14, 29, 58, 912345, tzinfo=plus_two)
    aligned = align_bucket_start_utc(ts)
    assert aligned == datetime(2026, 12, 13, 12, 15, 0, 0, tzinfo=UTC)
    assert aligned.tzinfo == UTC

    with pytest.raises(DomainValidationError):
        align_bucket_start_utc(datetime(2026, 12, 13, 12, 15, 0))  # naive

    with pytest.raises(DomainValidationError):
        align_bucket_start_utc("2026-12-13T12:15:00Z")  # type: ignore[arg-type]


def test_future_spike_at_or_after_as_of_cannot_leak_into_features() -> None:
    base_start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    as_of = base_start + timedelta(days=7, hours=4)

    clean_history = [
        ZoneBucketObservation(
            zone_id=ZONE_A,
            h3_resolution=H3_RESOLUTION,
            bucket_start=base_start + step * BUCKET_DELTA,
            order_count=(step % 7) + 1,
            total_weight_g=1000 * ((step % 7) + 1),
            is_observed=True,
        )
        for step in range(int((as_of - base_start) // BUCKET_DELTA))
    ]

    # Inject massive future spikes at as_of, as_of + 15m, and up to +6h.
    contaminated_history = list(clean_history) + [
        ZoneBucketObservation(
            zone_id=ZONE_A,
            h3_resolution=H3_RESOLUTION,
            bucket_start=as_of + future_step * BUCKET_DELTA,
            order_count=50_000 + future_step * 10_000,
            total_weight_g=99_000_000,
            is_observed=True,
        )
        for future_step in range(0, 25)
    ]

    for horizon in (15, 60, 120, 240):
        baseline_row = build_feature_row(
            clean_history,
            zone_id=ZONE_A,
            as_of=as_of,
            horizon_minutes=horizon,
        )
        contaminated_row = build_feature_row(
            contaminated_history,
            zone_id=ZONE_A,
            as_of=as_of,
            horizon_minutes=horizon,
        )
        assert contaminated_row == baseline_row
        assert baseline_row.feature_version == FEATURE_SCHEMA_VERSION
        assert baseline_row.missing_lag_count == 0
        assert baseline_row.is_new_zone is False
        assert baseline_row.lag_672_buckets is not None


def test_new_zone_and_missing_buckets_never_substitute_zero() -> None:
    as_of = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    other_zone_history = [
        ZoneBucketObservation(
            zone_id=ZONE_A,
            h3_resolution=H3_RESOLUTION,
            bucket_start=as_of - BUCKET_DELTA,
            order_count=9,
            total_weight_g=9000,
            is_observed=True,
        )
    ]

    # Completely unseen ZONE_B must report is_new_zone=True and explicit None lags.
    new_zone_row = build_feature_row(
        other_zone_history,
        zone_id=ZONE_B,
        as_of=as_of,
        horizon_minutes=15,
    )
    assert new_zone_row.is_new_zone is True
    assert new_zone_row.lag_1_bucket is None
    assert new_zone_row.lag_4_buckets is None
    assert new_zone_row.lag_96_buckets is None
    assert new_zone_row.lag_672_buckets is None
    assert new_zone_row.missing_lag_count == 4
    assert new_zone_row.rolling_mean_4 is None
    assert new_zone_row.rolling_mean_16 is None
    assert new_zone_row.rolling_observed_count_16 == 0

    # Sparse history with genuine zero-order bucket and explicit unobserved bucket:
    # - as_of - 15m: explicitly unobserved (is_observed=False) -> lag_1_bucket must be None
    # - as_of - 30m: genuine observed zero (order_count=0, is_observed=True)
    # - as_of - 60m: observed 6 orders -> lag_4_buckets == 6
    sparse_history = [
        ZoneBucketObservation(
            zone_id=ZONE_B,
            h3_resolution=H3_RESOLUTION,
            bucket_start=as_of - BUCKET_DELTA,
            order_count=0,
            total_weight_g=0,
            is_observed=False,
        ),
        ZoneBucketObservation(
            zone_id=ZONE_B,
            h3_resolution=H3_RESOLUTION,
            bucket_start=as_of - 2 * BUCKET_DELTA,
            order_count=0,
            total_weight_g=0,
            is_observed=True,
        ),
        ZoneBucketObservation(
            zone_id=ZONE_B,
            h3_resolution=H3_RESOLUTION,
            bucket_start=as_of - 4 * BUCKET_DELTA,
            order_count=6,
            total_weight_g=6000,
            is_observed=True,
        ),
    ]
    sparse_row = build_feature_row(
        sparse_history,
        zone_id=ZONE_B,
        as_of=as_of,
        horizon_minutes=60,
    )
    assert sparse_row.is_new_zone is False
    assert sparse_row.lag_1_bucket is None
    assert sparse_row.lag_4_buckets == 6
    assert sparse_row.lag_96_buckets is None
    assert sparse_row.lag_672_buckets is None
    assert sparse_row.missing_lag_count == 3
    # Only the 2 genuinely observed buckets (0 and 6) contribute -> mean 3.0 (not 6/3 or 6/4).
    assert sparse_row.rolling_observed_count_16 == 2
    assert sparse_row.rolling_mean_4 == pytest.approx(3.0)
    assert sparse_row.rolling_mean_16 == pytest.approx(3.0)


def test_cairo_timezone_friday_and_egypt_dst_transition() -> None:
    # Winter standard time in Egypt (UTC+2):
    # 2026-01-08T22:00:00Z == 2026-01-09T00:00:00+02:00 (Friday in Cairo, Thursday in UTC).
    winter_as_of = datetime(2026, 1, 8, 22, 0, tzinfo=UTC)
    winter_row = build_feature_row(
        (),
        zone_id=ZONE_A,
        as_of=winter_as_of,
        horizon_minutes=15,
    )
    assert winter_row.cairo_hour == 0
    assert winter_row.cairo_minute == 0
    assert winter_row.cairo_day_of_week == 4
    assert winter_row.is_friday is True
    assert winter_row.hour_sin == pytest.approx(0.0)
    assert winter_row.hour_cos == pytest.approx(1.0)

    # Egypt DST spring-forward transition (last Friday of April: 2026-04-24 00:00 -> 01:00+03:00):
    # 2026-04-23T21:45:00Z -> 2026-04-23T23:45:00+02:00 (Thursday 23:45 Cairo)
    # 2026-04-23T22:00:00Z -> 2026-04-24T01:00:00+03:00 (Friday 01:00 Cairo, hour 00 skipped!)
    before_dst = build_feature_row(
        (),
        zone_id=ZONE_A,
        as_of=datetime(2026, 4, 23, 21, 45, tzinfo=UTC),
        horizon_minutes=15,
    )
    after_dst = build_feature_row(
        (),
        zone_id=ZONE_A,
        as_of=datetime(2026, 4, 23, 22, 0, tzinfo=UTC),
        horizon_minutes=15,
    )
    assert (before_dst.cairo_hour, before_dst.cairo_minute) == (23, 45)
    assert before_dst.is_friday is False
    assert (after_dst.cairo_hour, after_dst.cairo_minute) == (1, 0)
    assert after_dst.is_friday is True
    assert math.isclose(
        after_dst.hour_sin**2 + after_dst.hour_cos**2,
        1.0,
        rel_tol=1e-12,
    )


def test_aggregate_order_events_to_buckets_bounded_zero_fill_and_no_future_fabrication() -> None:
    window_start = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    window_end = datetime(2026, 12, 13, 11, 0, tzinfo=UTC)

    e1 = _make_order_created_event(
        index=1,
        occurred_at=datetime(2026, 12, 13, 10, 4, 12, tzinfo=UTC),
        weight_g=1000,
    )
    e2 = _make_order_created_event(
        index=2,
        occurred_at=datetime(2026, 12, 13, 10, 14, 59, tzinfo=UTC),
        weight_g=2500,
    )
    # Event at exact window_end must NOT be included in [window_start, window_end).
    e_outside = _make_order_created_event(
        index=3,
        occurred_at=window_end,
        weight_g=9000,
    )
    # Non-order.created event must be ignored cleanly.
    accepted_payload = OrderAcceptedPayload(
        order_id=UUID(int=20_001),
        store_id=STORE_ID,
        accepted_at=datetime(2026, 12, 13, 10, 6, tzinfo=UTC),
    )
    e_accepted = EventEnvelope(
        event_id=UUID(int=99_001),
        event_type=EventType.ORDER_ACCEPTED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=UUID(int=20_001),
        occurred_at=datetime(2026, 12, 13, 10, 6, tzinfo=UTC),
        received_at=datetime(2026, 12, 13, 10, 6, tzinfo=UTC),
        idempotency_key="sim-order-accepted-1",
        actor=ActorRef(type=ActorType.SIMULATOR, id="test-sim"),
        payload=accepted_payload.model_dump(mode="json"),
    )

    bounded_obs = aggregate_order_events_to_buckets(
        (e1, e2, e_outside, e_accepted),
        start_utc=window_start,
        end_utc=window_end,
    )
    assert len(bounded_obs) == 4  # four 15m buckets in [10:00, 11:00) for ZONE_A
    assert [obs.bucket_start for obs in bounded_obs] == [
        window_start,
        window_start + BUCKET_DELTA,
        window_start + 2 * BUCKET_DELTA,
        window_start + 3 * BUCKET_DELTA,
    ]
    assert [obs.order_count for obs in bounded_obs] == [2, 0, 0, 0]
    assert [obs.total_weight_g for obs in bounded_obs] == [3500, 0, 0, 0]
    assert all(obs.is_observed for obs in bounded_obs)
    assert max(obs.bucket_start for obs in bounded_obs) < window_end

    # Without explicit bounds, zero-count buckets are NOT fabricated.
    unbounded_obs = aggregate_order_events_to_buckets((e1, e2))
    assert len(unbounded_obs) == 1
    assert unbounded_obs[0].order_count == 2


def test_feature_boundary_validation_rejects_invalid_inputs() -> None:
    as_of = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

    # Naive as_of rejected
    with pytest.raises(DomainValidationError):
        build_feature_row(
            (),
            zone_id=ZONE_A,
            as_of=datetime(2026, 12, 13, 12, 0),
            horizon_minutes=15,
        )

    # Unaligned as_of rejected
    with pytest.raises(DomainValidationError):
        build_feature_row(
            (),
            zone_id=ZONE_A,
            as_of=datetime(2026, 12, 13, 12, 7, tzinfo=UTC),
            horizon_minutes=15,
        )

    # Non-multiple-of-15 horizon rejected
    with pytest.raises(DomainValidationError):
        build_feature_row(
            (),
            zone_id=ZONE_A,
            as_of=as_of,
            horizon_minutes=20,
        )

    # Future CalendarWeatherContext (> as_of) rejected to prevent external signal leakage
    future_context = CalendarWeatherContext(
        bucket_start=as_of + BUCKET_DELTA,
        is_friday_cairo=False,
        is_ramadan=False,
        weather_factor=1.1,
    )
    with pytest.raises(DomainValidationError):
        build_feature_row(
            (),
            zone_id=ZONE_A,
            as_of=as_of,
            horizon_minutes=15,
            context=future_context,
        )
