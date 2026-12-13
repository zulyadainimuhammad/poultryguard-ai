"""Application commands for the accepted population persistence boundary.

This service records and retrieves source observations and coordinates paired
same-farm transfers and correction-request capture. It does not calculate a
population balance, approve corrections, or activate analytics.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.database import PopulationCountObservation, UnitOfWork


class PopulationApplicationService:
    """Coordinate population repository commands in UnitOfWork transactions."""

    def __init__(
        self,
        unit_of_work_factory: Callable[[], UnitOfWork] = UnitOfWork,
    ) -> None:
        self.unit_of_work_factory = unit_of_work_factory

    def record_count_observation(self, observation: PopulationCountObservation) -> str:
        """Persist one immutable observed count using its stable observation ID."""
        if not isinstance(observation, PopulationCountObservation):
            raise ValueError("observation must be a PopulationCountObservation.")
        with self.unit_of_work_factory() as uow:
            flock = uow.flocks.get_by_id(observation.flock_id)
            if flock is None:
                raise ValueError(
                    f"Flock with ID {observation.flock_id} does not exist."
                )
            if (
                observation.reporting_timezone is not None
                and observation.observed_at is not None
            ):
                effective_timezone = (
                    uow.population.get_effective_farm_reporting_timezone(
                        flock["farm_id"], observation.observed_at
                    )
                )
                if effective_timezone != observation.reporting_timezone:
                    raise ValueError(
                        "The observation timezone does not match the farm setting "
                        "effective at the observation time."
                    )
                local_date = observation.observed_at.astimezone(
                    ZoneInfo(effective_timezone)
                ).date()
                if observation.reporting_date != local_date:
                    raise ValueError(
                        "The reporting date does not match the observation's "
                        "farm-local date."
                    )
            return uow.population.create_count_observation(observation)

    def get_farm_reporting_timezone_history(self, farm_id: int) -> list[dict[str, Any]]:
        """Return timezone settings needed to interpret a local observation time."""
        self._positive_id(farm_id, "Farm ID")
        with self.unit_of_work_factory() as uow:
            if uow.farms.get_by_id(farm_id) is None:
                raise ValueError(f"Farm with ID {farm_id} does not exist.")
            return uow.population.get_farm_reporting_timezone_history(farm_id)

    def resolve_local_observation_time(
        self, farm_id: int, local_datetime: datetime
    ) -> tuple[datetime, date, str]:
        """Resolve entered wall time with effective farm timezone and DST checks."""
        if local_datetime.tzinfo is not None:
            raise ValueError("Enter a local date and time without a timezone offset.")
        settings = self.get_farm_reporting_timezone_history(farm_id)
        if not settings:
            raise ValueError(
                "This farm has no effective reporting timezone configured."
            )

        starts: list[datetime] = []
        zones: list[ZoneInfo] = []
        for setting in settings:
            try:
                zones.append(ZoneInfo(setting["timezone_name"]))
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(
                    "The farm has an invalid IANA reporting timezone setting."
                ) from exc
            starts.append(self._parse_utc(setting["effective_from_utc"]))

        matches: dict[datetime, tuple[date, str]] = {}
        for index, (setting, zone, start) in enumerate(
            zip(settings, zones, starts, strict=True)
        ):
            end = starts[index + 1] if index + 1 < len(starts) else None
            for fold in (0, 1):
                candidate = local_datetime.replace(tzinfo=zone, fold=fold)
                instant = candidate.astimezone(UTC)
                if instant.astimezone(zone).replace(tzinfo=None) != local_datetime:
                    continue
                if instant < start or (end is not None and instant >= end):
                    continue
                matches[instant] = (local_datetime.date(), setting["timezone_name"])

        if not matches:
            raise ValueError(
                "That local time is invalid or falls outside the farm's effective "
                "timezone settings. Check the date and time."
            )
        if len(matches) > 1:
            raise ValueError(
                "That local time is ambiguous because clocks change. Choose a "
                "different time."
            )
        instant, (reporting_date, timezone_name) = next(iter(matches.items()))
        return instant, reporting_date, timezone_name

    @staticmethod
    def _parse_utc(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)

    def get_count_observation_history(self, flock_id: int) -> list[dict[str, Any]]:
        """Retrieve count observations without interpreting them as balances."""
        self._positive_id(flock_id, "Flock ID")
        with self.unit_of_work_factory() as uow:
            if uow.flocks.get_by_id(flock_id) is None:
                raise ValueError(f"Flock with ID {flock_id} does not exist.")
            return uow.population.get_count_observation_history(flock_id)

    def post_same_farm_transfer(
        self,
        *,
        transfer_id: str,
        source_flock_id: int,
        destination_flock_id: int,
        quantity: int,
        effective_at: datetime,
        recorded_at: datetime,
        source_type: str,
        actor_attribution: str,
        source_reference: str | None = None,
        counterparty_reference: str | None = None,
        idempotency_key: str | None = None,
        out_event_id: str | None = None,
        in_event_id: str | None = None,
    ) -> str:
        """Post a paired same-farm transfer; this does not activate balances."""
        self._identifier(transfer_id, "Transfer ID")
        self._positive_id(source_flock_id, "Source flock ID")
        self._positive_id(destination_flock_id, "Destination flock ID")
        self._positive_id(quantity, "Transfer quantity")
        if source_flock_id == destination_flock_id:
            raise ValueError("Transfer source and destination must differ.")
        self._aware(effective_at, "Effective time")
        self._aware(recorded_at, "Recorded time")
        self._identifier(source_type, "Source type")
        self._identifier(actor_attribution, "Actor attribution")
        for value, label in (
            (source_reference, "Source reference"),
            (counterparty_reference, "Counterparty reference"),
            (idempotency_key, "Idempotency key"),
            (out_event_id, "Outflow event ID"),
            (in_event_id, "Inflow event ID"),
        ):
            self._optional_identifier(value, label)

        with self.unit_of_work_factory() as uow:
            return uow.population.post_transfer(
                transfer_id=transfer_id,
                source_flock_id=source_flock_id,
                destination_flock_id=destination_flock_id,
                quantity=quantity,
                effective_at=effective_at,
                recorded_at=recorded_at,
                source_type=source_type,
                actor_attribution=actor_attribution,
                source_reference=source_reference,
                counterparty_reference=counterparty_reference,
                idempotency_key=idempotency_key,
                out_event_id=out_event_id,
                in_event_id=in_event_id,
            )

    def request_correction(
        self,
        *,
        request_id: str,
        target_snapshot: str,
        proposed_payload: Mapping[str, Any],
        correction_reason: str,
        requested_at: datetime,
        recorded_at: datetime,
        requester_attribution: str,
        target_population_event_id: str | None = None,
        target_transfer_id: str | None = None,
        target_mortality_revision_id: str | None = None,
        requested_by_actor_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        """Capture a correction request only; this command cannot approve it."""
        self._identifier(request_id, "Request ID")
        self._identifier(target_snapshot, "Target snapshot")
        self._identifier(correction_reason, "Correction reason")
        self._identifier(requester_attribution, "Requester attribution")
        if not isinstance(proposed_payload, Mapping):
            raise ValueError("Proposed correction payload must be a mapping.")
        targets = (
            target_population_event_id,
            target_transfer_id,
            target_mortality_revision_id,
        )
        if sum(target is not None for target in targets) != 1:
            raise ValueError("A correction request must identify exactly one target.")
        for target, label in zip(
            targets,
            ("Population event ID", "Transfer ID", "Mortality revision ID"),
            strict=True,
        ):
            self._optional_identifier(target, label)
        self._optional_identifier(requested_by_actor_id, "Requester actor ID")
        self._optional_identifier(idempotency_key, "Idempotency key")
        self._aware(requested_at, "Requested time")
        self._aware(recorded_at, "Recorded time")

        with self.unit_of_work_factory() as uow:
            return uow.population.create_correction_request(
                request_id=request_id,
                target_snapshot=target_snapshot,
                proposed_payload=proposed_payload,
                correction_reason=correction_reason,
                requested_at=requested_at,
                recorded_at=recorded_at,
                requester_attribution=requester_attribution,
                target_population_event_id=target_population_event_id,
                target_transfer_id=target_transfer_id,
                target_mortality_revision_id=target_mortality_revision_id,
                requested_by_actor_id=requested_by_actor_id,
                idempotency_scope=(
                    "population_correction_request" if idempotency_key else None
                ),
                idempotency_key=idempotency_key,
            )

    @staticmethod
    def _identifier(value: str, label: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be a non-empty string.")

    @classmethod
    def _optional_identifier(cls, value: str | None, label: str) -> None:
        if value is not None:
            cls._identifier(value, label)

    @staticmethod
    def _positive_id(value: int, label: str) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{label} must be a positive integer.")

    @staticmethod
    def _aware(value: datetime, label: str) -> None:
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ValueError(f"{label} must include a timezone.")
