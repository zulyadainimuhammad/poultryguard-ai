from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any


def _validate_identifier(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def _validate_optional_identifier(value: str | None, field_name: str) -> None:
    if value is not None:
        _validate_identifier(value, field_name)


def _validate_optional_text(value: str | None, field_name: str) -> None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string or None.")


def _validate_positive_integer(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive whole number.")


def _validate_non_negative_integer(value: int, field_name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative whole number.")


def _normalize_utc(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{field_name} must be a timezone-aware datetime.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone.")
    return value.astimezone(UTC)


def _validate_optional_date(value: date | None, field_name: str) -> None:
    if value is not None and (
        not isinstance(value, date) or isinstance(value, datetime)
    ):
        raise ValueError(f"{field_name} must be a date, not a datetime.")


def _validate_string_tuple(value: tuple[str, ...], field_name: str) -> None:
    if not isinstance(value, tuple) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{field_name} must be a tuple of non-empty strings.")


def _validate_source_record_ids(value: tuple[int | str, ...]) -> None:
    if not isinstance(value, tuple):
        raise ValueError("source_record_ids must be an immutable tuple.")
    for source_id in value:
        if isinstance(source_id, bool) or not isinstance(source_id, (int, str)):
            raise ValueError("Each source record ID must be an integer or string.")
        if isinstance(source_id, int):
            _validate_positive_integer(source_id, "source record ID")
        else:
            _validate_identifier(source_id, "source record ID")


class PopulationOpeningBasisType(StrEnum):
    NEW_FLOCK_ZERO = "new_flock_zero"
    OBSERVED_COUNT = "observed_count"
    DOCUMENTED_RECORD = "documented_record"
    LEGACY_DERIVED = "legacy_derived"


class PopulationEventKind(StrEnum):
    INITIAL_PLACEMENT = "initial_placement"
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"
    MORTALITY = "mortality"
    CULLING = "culling"
    SALE = "sale"
    OTHER_REMOVAL = "other_removal"
    RECONCILIATION_ADJUSTMENT = "reconciliation_adjustment"
    REVERSAL = "reversal"


class PopulationReportingPrecision(StrEnum):
    EXACT_INSTANT = "exact_instant"
    REPORTING_PERIOD = "reporting_period"


class PopulationAdjustmentDirection(StrEnum):
    INCREASE = "increase"
    DECREASE = "decrease"


class MortalityReportingStatus(StrEnum):
    REPORTED = "reported"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"


class PopulationObservationStatus(StrEnum):
    OBSERVED = "observed"
    ESTIMATED = "estimated"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    INVALID = "invalid"


@dataclass(frozen=True)
class PopulationOpeningBasis:
    """Immutable opening population basis for one flock ledger boundary."""

    opening_id: str
    flock_id: int
    opening_population: int
    basis_type: PopulationOpeningBasisType
    effective_at: datetime
    recorded_at: datetime
    source_type: str
    source_record_ids: tuple[int | str, ...] = ()
    calculation_version: str | None = None
    evidence_reference: str | None = None
    known_limitations: tuple[str, ...] = ()
    product_owner_approval_reference: str | None = None
    actor_id: str | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.opening_id, "opening_id")
        _validate_positive_integer(self.flock_id, "flock_id")
        _validate_non_negative_integer(self.opening_population, "opening_population")
        if not isinstance(self.basis_type, PopulationOpeningBasisType):
            raise ValueError("basis_type must be a PopulationOpeningBasisType.")
        object.__setattr__(
            self, "effective_at", _normalize_utc(self.effective_at, "effective_at")
        )
        object.__setattr__(
            self, "recorded_at", _normalize_utc(self.recorded_at, "recorded_at")
        )
        _validate_identifier(self.source_type, "source_type")
        _validate_source_record_ids(self.source_record_ids)
        _validate_string_tuple(self.known_limitations, "known_limitations")
        _validate_optional_identifier(self.calculation_version, "calculation_version")
        _validate_optional_identifier(self.evidence_reference, "evidence_reference")
        _validate_optional_identifier(
            self.product_owner_approval_reference,
            "product_owner_approval_reference",
        )
        _validate_optional_identifier(self.actor_id, "actor_id")

        if self.basis_type is PopulationOpeningBasisType.NEW_FLOCK_ZERO:
            if self.opening_population != 0:
                raise ValueError("A new-flock zero basis must have population zero.")
        elif not self.product_owner_approval_reference:
            raise ValueError(
                "Existing-flock opening bases require product-owner approval."
            )
        elif not self.source_record_ids and not self.evidence_reference:
            raise ValueError(
                "Existing-flock opening bases require source records or evidence."
            )

        if self.basis_type is PopulationOpeningBasisType.LEGACY_DERIVED:
            if not self.calculation_version:
                raise ValueError(
                    "A legacy-derived basis requires a calculation_version."
                )
            if not self.source_record_ids:
                raise ValueError("A legacy-derived basis requires source_record_ids.")


@dataclass(frozen=True)
class PopulationEvent:
    """Immutable whole-bird population movement or adjustment contract."""

    event_id: str
    flock_id: int
    kind: PopulationEventKind
    quantity: int
    reporting_precision: PopulationReportingPrecision
    recorded_at: datetime
    source_type: str
    effective_at: datetime | None = None
    effective_period_start: datetime | None = None
    effective_period_end: datetime | None = None
    reporting_date: date | None = None
    reporting_timezone: str | None = None
    adjustment_direction: PopulationAdjustmentDirection | None = None
    reason: str | None = None
    source_reference: str | None = None
    actor_id: str | None = None
    daily_record_id: int | None = None
    mortality_revision_id: str | None = None
    transfer_id: str | None = None
    counterparty_flock_id: int | None = None
    reversal_of_event_id: str | None = None
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.event_id, "event_id")
        _validate_positive_integer(self.flock_id, "flock_id")
        _validate_positive_integer(self.quantity, "quantity")
        if not isinstance(self.kind, PopulationEventKind):
            raise ValueError("kind must be a PopulationEventKind.")
        if not isinstance(self.reporting_precision, PopulationReportingPrecision):
            raise ValueError(
                "reporting_precision must be a PopulationReportingPrecision."
            )
        _validate_identifier(self.source_type, "source_type")
        _validate_optional_identifier(self.reason, "reason")
        _validate_optional_identifier(self.source_reference, "source_reference")
        _validate_optional_identifier(self.actor_id, "actor_id")
        _validate_optional_identifier(self.idempotency_key, "idempotency_key")
        _validate_optional_date(self.reporting_date, "reporting_date")
        object.__setattr__(
            self, "recorded_at", _normalize_utc(self.recorded_at, "recorded_at")
        )

        if self.reporting_precision is PopulationReportingPrecision.EXACT_INSTANT:
            if self.reporting_date is not None or self.reporting_timezone is not None:
                raise ValueError(
                    "Exact-instant events cannot have reporting-period metadata."
                )
            if self.effective_at is None:
                raise ValueError("Exact-instant events require effective_at.")
            if (
                self.effective_period_start is not None
                or self.effective_period_end is not None
            ):
                raise ValueError(
                    "Exact-instant events cannot have an effective period."
                )
            object.__setattr__(
                self, "effective_at", _normalize_utc(self.effective_at, "effective_at")
            )
        else:
            if self.effective_at is not None:
                raise ValueError(
                    "Period-precision events must not invent an effective_at instant."
                )
            if self.effective_period_start is None or self.effective_period_end is None:
                raise ValueError(
                    "Period-precision events require start and end timestamps."
                )
            if self.reporting_date is None or self.reporting_timezone is None:
                raise ValueError(
                    "Period-precision events require reporting_date and "
                    "reporting_timezone."
                )
            _validate_identifier(self.reporting_timezone, "reporting_timezone")
            period_start = _normalize_utc(
                self.effective_period_start, "effective_period_start"
            )
            period_end = _normalize_utc(
                self.effective_period_end, "effective_period_end"
            )
            if period_start >= period_end:
                raise ValueError("The effective period end must follow its start.")
            object.__setattr__(self, "effective_period_start", period_start)
            object.__setattr__(self, "effective_period_end", period_end)

        if self.kind is PopulationEventKind.RECONCILIATION_ADJUSTMENT:
            if not isinstance(self.adjustment_direction, PopulationAdjustmentDirection):
                raise ValueError(
                    "Reconciliation adjustments require an explicit direction."
                )
        elif self.adjustment_direction is not None:
            raise ValueError(
                "adjustment_direction is only valid for reconciliation adjustments."
            )

        if (
            self.kind
            in {
                PopulationEventKind.CULLING,
                PopulationEventKind.OTHER_REMOVAL,
                PopulationEventKind.RECONCILIATION_ADJUSTMENT,
                PopulationEventKind.REVERSAL,
            }
            and self.reason is None
        ):
            raise ValueError(f"{self.kind.value} events require a reason.")

        is_transfer = self.kind in {
            PopulationEventKind.TRANSFER_IN,
            PopulationEventKind.TRANSFER_OUT,
        }
        if is_transfer:
            _validate_identifier(self.transfer_id or "", "transfer_id")
            if self.counterparty_flock_id is None:
                raise ValueError("Transfer events require a counterparty flock.")
            _validate_positive_integer(
                self.counterparty_flock_id, "counterparty_flock_id"
            )
            if self.counterparty_flock_id == self.flock_id:
                raise ValueError("A transfer counterparty must be a different flock.")
        elif self.transfer_id is not None or self.counterparty_flock_id is not None:
            raise ValueError("Transfer identifiers are only valid for transfer events.")

        if self.kind is PopulationEventKind.REVERSAL:
            _validate_identifier(
                self.reversal_of_event_id or "", "reversal_of_event_id"
            )
            if self.reversal_of_event_id == self.event_id:
                raise ValueError("A reversal cannot target itself.")
        elif self.reversal_of_event_id is not None:
            raise ValueError("reversal_of_event_id is only valid for reversal events.")

        if self.daily_record_id is not None:
            _validate_positive_integer(self.daily_record_id, "daily_record_id")
        if self.mortality_revision_id is not None:
            _validate_identifier(self.mortality_revision_id, "mortality_revision_id")
        if (self.daily_record_id is None) != (self.mortality_revision_id is None):
            raise ValueError(
                "daily_record_id and mortality_revision_id must be provided together."
            )
        if (
            self.daily_record_id is not None
            and self.kind is not PopulationEventKind.MORTALITY
        ):
            raise ValueError("Daily-record source links are only valid for mortality.")
        if self.daily_record_id is not None and (
            self.reporting_precision
            is not PopulationReportingPrecision.REPORTING_PERIOD
        ):
            raise ValueError(
                "Daily-record mortality events require reporting-period precision."
            )


@dataclass(frozen=True)
class DailyRecordMortalityRevision:
    """Immutable reported mortality assertion for one daily-record row."""

    revision_id: str
    daily_record_id: int
    revision_number: int
    record_date: date
    status: MortalityReportingStatus
    reported_mortality: int | None
    recorded_at: datetime
    source_type: str
    source_reference: str | None = None
    actor_id: str | None = None
    previous_revision_id: str | None = None
    reporting_timezone: str | None = None
    reporting_period_start: datetime | None = None
    reporting_period_end: datetime | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.revision_id, "revision_id")
        _validate_positive_integer(self.daily_record_id, "daily_record_id")
        _validate_positive_integer(self.revision_number, "revision_number")
        if not isinstance(self.record_date, date) or isinstance(
            self.record_date, datetime
        ):
            raise ValueError("record_date must be a date, not a datetime.")
        if not isinstance(self.status, MortalityReportingStatus):
            raise ValueError("status must be a MortalityReportingStatus.")
        _validate_identifier(self.source_type, "source_type")
        object.__setattr__(
            self, "recorded_at", _normalize_utc(self.recorded_at, "recorded_at")
        )

        if self.status is MortalityReportingStatus.REPORTED:
            if self.reported_mortality is None:
                raise ValueError("Reported mortality requires a reported value.")
            _validate_non_negative_integer(
                self.reported_mortality, "reported_mortality"
            )
        elif self.reported_mortality is not None:
            raise ValueError(
                "Missing or unavailable mortality requires a NULL reported value."
            )

        if self.revision_number == 1 and self.previous_revision_id is not None:
            raise ValueError("Revision 1 cannot have a predecessor.")
        if self.revision_number > 1:
            _validate_identifier(
                self.previous_revision_id or "", "previous_revision_id"
            )

        _validate_optional_identifier(self.reporting_timezone, "reporting_timezone")
        _validate_optional_identifier(self.source_reference, "source_reference")
        _validate_optional_identifier(self.actor_id, "actor_id")
        period_bounds = (
            self.reporting_period_start,
            self.reporting_period_end,
        )
        if any(bound is not None for bound in period_bounds):
            if any(bound is None for bound in period_bounds):
                raise ValueError(
                    "Both reporting-period bounds must be provided together."
                )
            if self.reporting_timezone is None:
                raise ValueError(
                    "Reporting-period bounds require an explicit farm timezone."
                )
            period_start = _normalize_utc(
                self.reporting_period_start, "reporting_period_start"
            )
            period_end = _normalize_utc(
                self.reporting_period_end, "reporting_period_end"
            )
            if period_start >= period_end:
                raise ValueError("The reporting period end must follow its start.")
            object.__setattr__(self, "reporting_period_start", period_start)
            object.__setattr__(self, "reporting_period_end", period_end)


@dataclass(frozen=True)
class PopulationCountObservation:
    """Immutable direct live-bird count, separate from calculated population."""

    observation_id: str
    flock_id: int
    status: PopulationObservationStatus
    count: int | None
    recorded_at: datetime
    source_type: str
    method: str
    observed_at: datetime | None = None
    reporting_date: date | None = None
    reporting_timezone: str | None = None
    source_reference: str | None = None
    actor_id: str | None = None
    coverage_limitations: tuple[str, ...] = ()
    evidence_reference: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        _validate_identifier(self.observation_id, "observation_id")
        _validate_positive_integer(self.flock_id, "flock_id")
        if not isinstance(self.status, PopulationObservationStatus):
            raise ValueError("status must be a PopulationObservationStatus.")
        _validate_identifier(self.source_type, "source_type")
        _validate_identifier(self.method, "method")
        _validate_optional_identifier(self.reporting_timezone, "reporting_timezone")
        _validate_optional_identifier(self.source_reference, "source_reference")
        _validate_optional_identifier(self.actor_id, "actor_id")
        _validate_optional_identifier(self.evidence_reference, "evidence_reference")
        _validate_optional_text(self.notes, "notes")
        object.__setattr__(
            self, "recorded_at", _normalize_utc(self.recorded_at, "recorded_at")
        )
        if self.observed_at is not None:
            object.__setattr__(
                self, "observed_at", _normalize_utc(self.observed_at, "observed_at")
            )
        _validate_optional_date(self.reporting_date, "reporting_date")
        _validate_string_tuple(self.coverage_limitations, "coverage_limitations")

        if self.status in {
            PopulationObservationStatus.OBSERVED,
            PopulationObservationStatus.ESTIMATED,
        }:
            if self.count is None:
                raise ValueError(f"{self.status.value} observations require a count.")
            _validate_non_negative_integer(self.count, "count")
            if self.observed_at is None:
                raise ValueError(
                    f"{self.status.value} observations require observed_at."
                )
        elif self.status in {
            PopulationObservationStatus.MISSING,
            PopulationObservationStatus.UNAVAILABLE,
        }:
            if self.count is not None:
                raise ValueError(
                    "Missing or unavailable observations require a NULL count."
                )
        elif self.count is not None:
            _validate_non_negative_integer(self.count, "count")


@dataclass
class Farm:
    farm_name: str
    farmer_name: str
    location: str | None = None
    phone: str | None = None
    email: str | None = None
    production_type: str | None = None


@dataclass
class Flock:
    farm_id: int
    flock_name: str
    species: str
    production_type: str | None = None
    breed: str | None = None
    initial_count: int = 0
    stocking_date: str | None = None
    status: str = "active"


@dataclass
class DailyRecord:
    flock_id: int
    record_date: str
    feed_kg: float | None = None
    water_litres: float | None = None
    mortality: int = 0
    average_weight_kg: float | None = None
    temperature_c: float | None = None
    humidity_percent: float | None = None
    notes: str | None = None


@dataclass(frozen=True)
class MeasurementObservation:
    """An immutable, provenance-aware observation of one flock metric."""

    observation_id: str
    flock_id: int
    record_date: str
    metric_name: str
    value_numeric: int | float | None
    unit: str
    recorded_at: str
    daily_record_id: int | None = None
    observed_at: str | None = None
    source_type: str = "manual_entry"
    entered_by_user_id: str | None = None
    device_id: str | None = None
    import_batch_id: str | None = None
    source_reference: str | None = None
    calibration_reference: str | None = None
    calculation_method: str | None = None
    calculation_version: str | None = None
    quality_status: str = "observed"
    supersedes_observation_id: str | None = None
    correction_reason: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class MeasurementCorrectionRequest:
    """An immutable proposal to correct one exact observation."""

    request_id: str
    target_observation_id: str
    proposed_value_numeric: int | float
    correction_reason: str
    requested_at: str
    requested_by_user_id: str | None = None


@dataclass(frozen=True)
class MeasurementCorrectionRequestEvent:
    """One immutable terminal decision on a correction request."""

    event_id: str
    request_id: str
    outcome: str
    outcome_reason: str
    event_at: str
    created_observation_id: str | None = None
    reviewed_by_user_id: str | None = None


@dataclass(frozen=True)
class CorrectionDecisionResult:
    """The terminal result of approving, rejecting or invalidating a request."""

    outcome: str
    event_id: str
    created_observation_id: str | None = None


@dataclass(frozen=True)
class MeasurementQualityReviewEvent:
    """An immutable accept/reject decision for one pending observation."""

    event_id: str
    observation_id: str
    decision: str
    review_reason: str
    reviewed_at: str
    reviewed_by_user_id: str | None = None


@dataclass(frozen=True)
class EffectiveMeasurementQualityStatus:
    """Expose the immutable raw status separately from its derived status."""

    observation_id: str
    raw_quality_status: str
    effective_quality_status: str


@dataclass(frozen=True)
class MeasurementAuditHistory:
    """Structured read-only audit data for one correction chain."""

    queried_observation_id: str
    observations: tuple[dict[str, Any], ...]
    correction_requests: tuple[dict[str, Any], ...]
    correction_events: tuple[dict[str, Any], ...]
    quality_review_events: tuple[dict[str, Any], ...]
