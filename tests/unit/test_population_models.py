"""Tests for immutable population domain models."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from app.database import (
    DailyRecordMortalityRevision,
    MortalityReportingStatus,
    PopulationAdjustmentDirection,
    PopulationCountObservation,
    PopulationEvent,
    PopulationEventKind,
    PopulationObservationStatus,
    PopulationOpeningBasis,
    PopulationOpeningBasisType,
    PopulationReportingPrecision,
)

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
RECORD_DATE = date(2026, 12, 1)


def _opening_basis(
    *,
    opening_population: int = 0,
    basis_type: PopulationOpeningBasisType = (
        PopulationOpeningBasisType.NEW_FLOCK_ZERO
    ),
    effective_at: datetime = NOW,
    recorded_at: datetime = NOW,
    source_record_ids: tuple[int | str, ...] = (),
    calculation_version: str | None = None,
    product_owner_approval_reference: str | None = None,
) -> PopulationOpeningBasis:
    return PopulationOpeningBasis(
        opening_id="opening-1",
        flock_id=7,
        opening_population=opening_population,
        basis_type=basis_type,
        effective_at=effective_at,
        recorded_at=recorded_at,
        source_type="manual_entry",
        source_record_ids=source_record_ids,
        calculation_version=calculation_version,
        product_owner_approval_reference=product_owner_approval_reference,
    )


def _event(
    *,
    kind: PopulationEventKind = PopulationEventKind.MORTALITY,
    quantity: int = 1,
    reporting_precision: PopulationReportingPrecision = (
        PopulationReportingPrecision.EXACT_INSTANT
    ),
    effective_at: datetime | None = NOW,
    recorded_at: datetime = NOW,
    adjustment_direction: PopulationAdjustmentDirection | None = None,
    reason: str | None = None,
    effective_period_start: datetime | None = None,
    effective_period_end: datetime | None = None,
    reporting_date: date | None = None,
    reporting_timezone: str | None = None,
    daily_record_id: int | None = None,
    mortality_revision_id: str | None = None,
) -> PopulationEvent:
    return PopulationEvent(
        event_id="event-1",
        flock_id=7,
        kind=kind,
        quantity=quantity,
        reporting_precision=reporting_precision,
        recorded_at=recorded_at,
        source_type="manual_entry",
        effective_at=effective_at,
        effective_period_start=effective_period_start,
        effective_period_end=effective_period_end,
        reporting_date=reporting_date,
        reporting_timezone=reporting_timezone,
        adjustment_direction=adjustment_direction,
        reason=reason,
        daily_record_id=daily_record_id,
        mortality_revision_id=mortality_revision_id,
    )


def _mortality_revision(
    *,
    status: MortalityReportingStatus = MortalityReportingStatus.REPORTED,
    reported_mortality: int | None = 0,
    record_date: date = RECORD_DATE,
    recorded_at: datetime = NOW,
) -> DailyRecordMortalityRevision:
    return DailyRecordMortalityRevision(
        revision_id="revision-1",
        daily_record_id=12,
        revision_number=1,
        record_date=record_date,
        status=status,
        reported_mortality=reported_mortality,
        recorded_at=recorded_at,
        source_type="daily_record",
    )


def _count_observation(
    *,
    status: PopulationObservationStatus = PopulationObservationStatus.OBSERVED,
    count: int | None = 0,
    observed_at: datetime | None = NOW,
    recorded_at: datetime = NOW,
    reporting_date: date | None = RECORD_DATE,
) -> PopulationCountObservation:
    return PopulationCountObservation(
        observation_id="count-1",
        flock_id=7,
        status=status,
        count=count,
        recorded_at=recorded_at,
        source_type="manual_entry",
        method="whole-flock count",
        observed_at=observed_at,
        reporting_date=reporting_date,
    )


def test_zero_opening_basis_and_positive_initial_placement_are_distinct():
    opening = _opening_basis()
    placement = _event(
        kind=PopulationEventKind.INITIAL_PLACEMENT,
        quantity=25,
    )

    assert opening.opening_population == 0
    assert placement.quantity == 25
    assert placement.kind is PopulationEventKind.INITIAL_PLACEMENT


@pytest.mark.parametrize("quantity", [0, -1, 1.5, True])
def test_population_movement_requires_positive_whole_quantity(quantity):
    with pytest.raises(ValueError, match="quantity must be a positive whole number"):
        _event(quantity=quantity)


@pytest.mark.parametrize("opening_population", [-1, 1.5, True])
def test_opening_population_requires_non_negative_whole_count(opening_population):
    with pytest.raises(
        ValueError, match="opening_population must be a non-negative whole number"
    ):
        _opening_basis(opening_population=opening_population)


def test_new_flock_opening_basis_must_be_zero():
    with pytest.raises(ValueError, match="must have population zero"):
        _opening_basis(opening_population=1)


def test_legacy_derived_opening_basis_requires_version_sources_and_approval():
    basis = _opening_basis(
        opening_population=80,
        basis_type=PopulationOpeningBasisType.LEGACY_DERIVED,
        source_record_ids=(12, "legacy-row-13"),
        calculation_version="legacy-opening-v1",
        product_owner_approval_reference="decision-4",
    )

    assert basis.source_record_ids == (12, "legacy-row-13")
    assert basis.calculation_version == "legacy-opening-v1"

    with pytest.raises(ValueError, match="calculation_version"):
        _opening_basis(
            opening_population=80,
            basis_type=PopulationOpeningBasisType.LEGACY_DERIVED,
            source_record_ids=(12,),
            product_owner_approval_reference="decision-4",
        )


def test_adjustment_requires_explicit_direction():
    with pytest.raises(ValueError, match="require an explicit direction"):
        _event(
            kind=PopulationEventKind.RECONCILIATION_ADJUSTMENT,
            reason="reviewed discrepancy",
        )

    adjustment = _event(
        kind=PopulationEventKind.RECONCILIATION_ADJUSTMENT,
        adjustment_direction=PopulationAdjustmentDirection.DECREASE,
        reason="reviewed discrepancy",
    )
    assert adjustment.adjustment_direction is PopulationAdjustmentDirection.DECREASE


def test_period_precision_requires_aware_bounds_without_invented_instant():
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 2, tzinfo=UTC)
    event = _event(
        reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
        effective_at=None,
        effective_period_start=start,
        effective_period_end=end,
        reporting_date=RECORD_DATE,
        reporting_timezone="Africa/Lagos",
    )

    assert event.effective_at is None
    assert event.effective_period_start == start
    assert event.effective_period_end == end

    with pytest.raises(ValueError, match="must not invent an effective_at"):
        _event(
            reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
            effective_at=NOW,
            effective_period_start=start,
            effective_period_end=end,
            reporting_date=RECORD_DATE,
            reporting_timezone="Africa/Lagos",
        )


def test_period_precision_requires_reporting_date_and_timezone():
    period = {
        "reporting_precision": PopulationReportingPrecision.REPORTING_PERIOD,
        "effective_at": None,
        "effective_period_start": datetime(2026, 12, 1, tzinfo=UTC),
        "effective_period_end": datetime(2026, 12, 2, tzinfo=UTC),
    }

    with pytest.raises(ValueError, match="reporting_date and reporting_timezone"):
        _event(**period)
    with pytest.raises(ValueError, match="reporting_date and reporting_timezone"):
        _event(**period, reporting_date=RECORD_DATE)
    with pytest.raises(ValueError, match="reporting_date and reporting_timezone"):
        _event(**period, reporting_timezone="Africa/Lagos")


def test_period_precision_requires_date_only_reporting_date_and_timezone():
    with pytest.raises(ValueError, match="date, not a datetime"):
        _event(
            reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
            effective_at=None,
            effective_period_start=NOW,
            effective_period_end=datetime(2026, 12, 2, tzinfo=UTC),
            reporting_date=NOW,
            reporting_timezone="Africa/Lagos",
        )

    with pytest.raises(ValueError, match="reporting_timezone must be a non-empty"):
        _event(
            reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
            effective_at=None,
            effective_period_start=NOW,
            effective_period_end=datetime(2026, 12, 2, tzinfo=UTC),
            reporting_date=RECORD_DATE,
            reporting_timezone=" ",
        )


def test_exact_instant_ordinary_movement_accepts_no_reporting_period_metadata():
    event = _event(kind=PopulationEventKind.INITIAL_PLACEMENT)

    assert event.reporting_precision is PopulationReportingPrecision.EXACT_INSTANT
    assert event.reporting_date is None
    assert event.reporting_timezone is None


def test_exact_instant_event_rejects_reporting_period_metadata():
    with pytest.raises(ValueError, match="cannot have reporting-period metadata"):
        _event(
            kind=PopulationEventKind.INITIAL_PLACEMENT,
            reporting_date=RECORD_DATE,
        )


def test_daily_record_mortality_event_requires_reporting_period_metadata():
    with pytest.raises(ValueError, match="require reporting-period precision"):
        _event(
            kind=PopulationEventKind.MORTALITY,
            daily_record_id=12,
            mortality_revision_id="revision-1",
        )

    event = _event(
        kind=PopulationEventKind.MORTALITY,
        reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
        effective_at=None,
        effective_period_start=NOW,
        effective_period_end=datetime(2026, 12, 2, tzinfo=UTC),
        reporting_date=RECORD_DATE,
        reporting_timezone="Africa/Lagos",
        daily_record_id=12,
        mortality_revision_id="revision-1",
    )

    assert event.daily_record_id == 12
    assert event.mortality_revision_id == "revision-1"
    assert event.reporting_date == RECORD_DATE
    assert event.reporting_timezone == "Africa/Lagos"


@pytest.mark.parametrize(
    ("status", "value"),
    [
        (MortalityReportingStatus.REPORTED, 0),
        (MortalityReportingStatus.REPORTED, 4),
        (MortalityReportingStatus.MISSING, None),
        (MortalityReportingStatus.UNAVAILABLE, None),
    ],
)
def test_mortality_revision_preserves_status_and_nullable_value(status, value):
    revision = _mortality_revision(status=status, reported_mortality=value)

    assert revision.status is status
    assert revision.reported_mortality == value
    assert revision.record_date == RECORD_DATE


@pytest.mark.parametrize(
    ("status", "value"),
    [
        (MortalityReportingStatus.REPORTED, None),
        (MortalityReportingStatus.MISSING, 0),
        (MortalityReportingStatus.UNAVAILABLE, 0),
        (MortalityReportingStatus.REPORTED, True),
        (MortalityReportingStatus.REPORTED, 1.5),
    ],
)
def test_mortality_revision_rejects_invalid_status_value_pairs(status, value):
    with pytest.raises(ValueError):
        _mortality_revision(status=status, reported_mortality=value)


def test_mortality_record_date_is_date_only_not_an_instant():
    with pytest.raises(ValueError, match="date, not a datetime"):
        _mortality_revision(record_date=NOW)


@pytest.mark.parametrize(
    "status",
    [
        PopulationObservationStatus.OBSERVED,
        PopulationObservationStatus.ESTIMATED,
    ],
)
def test_zero_is_a_valid_observed_or_estimated_count(status):
    observation = _count_observation(status=status, count=0)

    assert observation.count == 0
    assert observation.status is status


@pytest.mark.parametrize(
    "status",
    [PopulationObservationStatus.MISSING, PopulationObservationStatus.UNAVAILABLE],
)
def test_missing_and_unavailable_counts_are_not_zero(status):
    observation = _count_observation(
        status=status,
        count=None,
        observed_at=None,
    )

    assert observation.count is None
    assert observation.status is status


@pytest.mark.parametrize(
    ("status", "count", "observed_at"),
    [
        (PopulationObservationStatus.OBSERVED, None, NOW),
        (PopulationObservationStatus.MISSING, 0, None),
        (PopulationObservationStatus.UNAVAILABLE, 0, None),
        (PopulationObservationStatus.OBSERVED, True, NOW),
        (PopulationObservationStatus.OBSERVED, 1.5, NOW),
        (PopulationObservationStatus.OBSERVED, 0, None),
    ],
)
def test_observation_rejects_invalid_status_count_combinations(
    status, count, observed_at
):
    with pytest.raises(ValueError):
        _count_observation(status=status, count=count, observed_at=observed_at)


def test_aware_instants_are_normalized_to_utc():
    offset = timezone(timedelta(hours=2))
    local_time = datetime(2026, 12, 1, 14, tzinfo=offset)

    revision = _mortality_revision(recorded_at=local_time)
    observation = _count_observation(recorded_at=local_time)

    assert revision.recorded_at == NOW
    assert observation.recorded_at == NOW


def test_naive_instants_are_rejected():
    naive = datetime(2026, 12, 1, 12)

    with pytest.raises(ValueError, match="must include a timezone"):
        _event(effective_at=naive)
    with pytest.raises(ValueError, match="must include a timezone"):
        _opening_basis(recorded_at=naive)
    with pytest.raises(ValueError, match="must include a timezone"):
        _mortality_revision(recorded_at=naive)
    with pytest.raises(ValueError, match="must include a timezone"):
        _count_observation(observed_at=naive)


def test_population_records_are_frozen():
    records = [
        _opening_basis(),
        _event(),
        _mortality_revision(),
        _count_observation(),
    ]

    for record in records:
        with pytest.raises(FrozenInstanceError):
            record.flock_id = 99
