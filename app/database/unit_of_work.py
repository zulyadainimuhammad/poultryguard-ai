"""Shared SQLite transaction boundary for multi-repository use cases."""

import sqlite3
from collections.abc import Callable

from .connection import get_connection
from .population_repositories import (
    MortalityContributionRepository,
    PopulationOpeningBasisRepository,
    PopulationRepository,
)
from .repositories import (
    DailyRecordRepository,
    FarmRepository,
    FlockRepository,
    MeasurementCorrectionRequestEventRepository,
    MeasurementCorrectionRequestRepository,
    MeasurementObservationRepository,
    MeasurementQualityReviewEventRepository,
    MeasurementQueryRepository,
)


class UnitOfWork:
    """Coordinate repositories on one connection and one write transaction.

    The Unit-of-Work owns the connection it creates. Repositories receive that
    connection but never commit or close it. Exiting the Unit-of-Work commits
    when the body succeeds and rolls back when the body raises, then closes the
    connection explicitly at transaction exit.

    A write-oriented transaction starts with BEGIN IMMEDIATE so concurrent
    writers do not both validate against the same pre-write state.
    """

    def __init__(
        self,
        connection_factory: Callable[[], sqlite3.Connection] | None = None,
    ) -> None:
        self._connection_factory = connection_factory or get_connection
        self._connection: sqlite3.Connection | None = None

        self.farms: FarmRepository
        self.flocks: FlockRepository
        self.daily_records: DailyRecordRepository
        self.measurement_observations: MeasurementObservationRepository
        self.measurement_correction_requests: MeasurementCorrectionRequestRepository
        self.measurement_correction_request_events: (
            MeasurementCorrectionRequestEventRepository
        )
        self.measurement_quality_review_events: MeasurementQualityReviewEventRepository
        self.measurement_queries: MeasurementQueryRepository
        self.population_openings: PopulationOpeningBasisRepository
        self.mortality_contributions: MortalityContributionRepository
        self.population: PopulationRepository

    @property
    def connection(self) -> sqlite3.Connection:
        """Return the active transaction connection."""
        if self._connection is None:
            raise RuntimeError("UnitOfWork must be entered before use.")
        return self._connection

    def __enter__(self) -> "UnitOfWork":
        if self._connection is not None:
            raise RuntimeError("UnitOfWork is already active.")

        connection = self._connection_factory()
        try:
            connection.execute("BEGIN IMMEDIATE")
        except BaseException:
            connection.close()
            raise

        self._connection = connection
        self.farms = FarmRepository(connection=connection)
        self.flocks = FlockRepository(connection=connection)
        self.daily_records = DailyRecordRepository(connection=connection)
        self.measurement_observations = MeasurementObservationRepository(
            connection=connection
        )
        self.measurement_correction_requests = MeasurementCorrectionRequestRepository(
            connection=connection
        )
        self.measurement_correction_request_events = (
            MeasurementCorrectionRequestEventRepository(connection=connection)
        )
        self.measurement_quality_review_events = (
            MeasurementQualityReviewEventRepository(connection=connection)
        )
        self.measurement_queries = MeasurementQueryRepository(connection=connection)
        self.population_openings = PopulationOpeningBasisRepository(connection)
        self.mortality_contributions = MortalityContributionRepository(connection)
        self.population = PopulationRepository(connection)
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool | None:
        connection = self._connection
        self._connection = None

        if connection is None:
            return False

        try:
            if exc_type is None:
                try:
                    population_schema = connection.execute(
                        """SELECT 1 FROM sqlite_master
                           WHERE type = 'table'
                             AND name = 'population_projection_write_intents'"""
                    ).fetchone()
                    if population_schema is not None:
                        unresolved = connection.execute(
                            "SELECT intent_id FROM population_projection_write_intents "
                            "WHERE status = 'pending' LIMIT 1"
                        ).fetchone()
                        active = connection.execute(
                            "SELECT intent_id FROM "
                            "population_projection_write_intent_current LIMIT 1"
                        ).fetchone()
                        if unresolved is not None or active is not None:
                            raise RuntimeError(
                                "UnitOfWork cannot commit unresolved population "
                                "projection intents."
                            )
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
            else:
                connection.rollback()
        finally:
            connection.close()

        return False
