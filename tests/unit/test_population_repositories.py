from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from app.database import (
    DailyRecord,
    DailyRecordMortalityRevision,
    MortalityReportingStatus,
    PopulationCountObservation,
    PopulationEvent,
    PopulationEventKind,
    PopulationObservationStatus,
    PopulationOpeningBasis,
    PopulationOpeningBasisType,
    PopulationReportingPrecision,
    UnitOfWork,
)
from app.database import connection as database_connection
from app.database.migrations.runner import migrate
from app.database.population_policy import (
    POLICY_DEFINITION_HASH,
    POLICY_VERSION,
    membership_manifest_hash,
)

UTC_START = datetime(2026, 1, 1, tzinfo=UTC)
UTC_PERIOD_START = datetime(2026, 1, 2, tzinfo=UTC)
UTC_PERIOD_END = datetime(2026, 1, 3, tzinfo=UTC)
UTC_RECORDED = datetime(2026, 1, 3, 12, tzinfo=UTC)


def _ready_db(tmp_path, monkeypatch, *, daily_mortality: int = 0):
    database_path = tmp_path / "population-repositories.sqlite3"
    monkeypatch.setattr(database_connection, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database_connection, "DATABASE_PATH", database_path)
    database_connection.initialise_database()
    with database_connection.get_connection() as connection:
        migrate(connection)
        farm_id = connection.execute(
            "INSERT INTO farms (farm_name, farmer_name) VALUES ('Farm', 'Operator')"
        ).lastrowid
        flock_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Flock', 'Chicken', 100)""",
            (farm_id,),
        ).lastrowid
        daily_id = connection.execute(
            """INSERT INTO daily_records (flock_id, record_date, mortality)
               VALUES (?, '2026-01-02', ?)""",
            (flock_id, daily_mortality),
        ).lastrowid
        connection.execute(
            """INSERT INTO farm_reporting_timezone_history (
                   timezone_setting_id, farm_id, timezone_name,
                   effective_from_utc, recorded_at_utc, source_type,
                   actor_attribution
               ) VALUES ('tz-1', ?, 'UTC', ?, ?, 'manual_entry', 'self_reported')""",
            (farm_id, "2026-01-01T00:00:00.000000Z", "2026-01-01T00:00:00.000000Z"),
        )
        connection.execute(
            """INSERT INTO population_opening_bases (
                   opening_id, flock_id, timezone_setting_id, opening_population,
                   basis_type, effective_at, recorded_at, source_type,
                   known_limitations, actor_attribution
               ) VALUES ('opening-1', ?, 'tz-1', 0, 'new_flock_zero', ?, ?,
                         'manual_entry', '[]', 'self_reported')""",
            (flock_id, "2026-01-01T00:00:00.000000Z", "2026-01-01T00:00:00.000000Z"),
        )
    return database_path, farm_id, flock_id, daily_id


def _ready_transfer_pair(tmp_path, monkeypatch):
    database_path, farm_id, source_id, _ = _ready_db(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        destination_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Destination', 'Chicken', 20)""",
            (farm_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO population_opening_bases (
                   opening_id, flock_id, timezone_setting_id, opening_population,
                   basis_type, effective_at, recorded_at, source_type,
                   known_limitations, actor_attribution
               ) VALUES ('opening-dest', ?, 'tz-1', 0, 'new_flock_zero', ?, ?,
                         'manual_entry', '[]', 'self_reported')""",
            (
                destination_id,
                "2026-01-01T00:00:00.000000Z",
                "2026-01-01T00:00:00.000000Z",
            ),
        )
    return source_id, destination_id


def _revision(
    revision_id: str,
    daily_id: int,
    *,
    number: int,
    quantity: int,
    previous: str | None = None,
) -> DailyRecordMortalityRevision:
    return DailyRecordMortalityRevision(
        revision_id=revision_id,
        daily_record_id=daily_id,
        revision_number=number,
        record_date=date(2026, 1, 2),
        status=MortalityReportingStatus.REPORTED,
        reported_mortality=quantity,
        recorded_at=UTC_RECORDED,
        source_type="farm_report",
        previous_revision_id=previous,
        reporting_timezone="UTC",
        reporting_period_start=UTC_PERIOD_START,
        reporting_period_end=UTC_PERIOD_END,
    )


def _add_contribution(
    uow,
    daily_id: int,
    contribution_id: str,
    quantity: int,
    *,
    idempotency_key: str | None = None,
    recorded_at: datetime = UTC_RECORDED,
) -> str:
    return uow.mortality_contributions.create(
        contribution_id=contribution_id,
        daily_record_id=daily_id,
        source_namespace="farm_report",
        recorded_at=recorded_at,
        actor_attribution="self_reported",
        status="reported",
        reported_quantity=quantity,
        idempotency_scope="daily-report",
        idempotency_key=idempotency_key or contribution_id,
    )


def _stage_projection_intent(uow, daily_id: int) -> None:
    _add_contribution(uow, daily_id, "projection-contribution", 2)
    uow.population.create_initial_aggregate(
        _revision("projection-aggregate-1", daily_id, number=1, quantity=2),
        memberships={"projection-contribution:1": "additive"},
    )
    successor = _revision(
        "projection-aggregate-2",
        daily_id,
        number=2,
        quantity=2,
        previous="projection-aggregate-1",
    )
    uow.population._insert_aggregate(
        successor,
        "self_reported",
        {"projection-contribution:1": "additive"},
        POLICY_VERSION,
    )
    uow.connection.execute(
        """INSERT INTO population_projection_write_intents (
               intent_id, daily_record_id, aggregate_revision_id,
               expected_old_mortality, expected_mortality, status, created_at
           ) VALUES ('projection-intent-1', ?, 'projection-aggregate-2',
                     2, 2, 'pending', ?)""",
        (daily_id, "2026-01-03T12:00:00.000000Z"),
    )
    uow.connection.execute(
        """INSERT INTO population_projection_write_intent_current
           (daily_record_id, intent_id) VALUES (?, 'projection-intent-1')""",
        (daily_id,),
    )


def test_contribution_creation_is_idempotent_and_history_is_append_only(
    tmp_path, monkeypatch
):
    _, _, _, daily_id = _ready_db(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        first = _add_contribution(uow, daily_id, "contribution-1", 2)
        retry = _add_contribution(
            uow,
            daily_id,
            "new-client-id",
            2,
            idempotency_key="contribution-1",
        )
        assert retry == first
        timezone_equivalent = UTC_RECORDED.astimezone(timezone(timedelta(hours=-8)))
        assert (
            _add_contribution(
                uow,
                daily_id,
                "timezone-retry-id",
                2,
                idempotency_key="contribution-1",
                recorded_at=timezone_equivalent,
            )
            == first
        )
        with pytest.raises(ValueError, match="different payload"):
            _add_contribution(
                uow,
                daily_id,
                "changed-time-id",
                2,
                idempotency_key="contribution-1",
                recorded_at=UTC_RECORDED + timedelta(seconds=1),
            )
        with pytest.raises(ValueError, match="different payload"):
            uow.mortality_contributions.create(
                contribution_id="contribution-2",
                daily_record_id=daily_id,
                source_namespace="farm_report",
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                status="reported",
                reported_quantity=3,
                idempotency_scope="daily-report",
                idempotency_key="contribution-1",
            )
        with pytest.raises(ValueError, match="different payload"):
            uow.mortality_contributions.create(
                contribution_id="contribution-actor-retry",
                daily_record_id=daily_id,
                source_namespace="farm_report",
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                actor_id="different-actor",
                status="reported",
                reported_quantity=2,
                idempotency_scope="daily-report",
                idempotency_key="contribution-1",
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            uow.connection.execute(
                "UPDATE daily_mortality_contribution_revisions "
                "SET reported_quantity = 8 WHERE revision_id = 'contribution-1:1'"
            )


def test_aggregate_uses_only_explicit_additive_members_and_syncs_projection(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        _add_contribution(uow, daily_id, "contribution-a", 2)
        _add_contribution(uow, daily_id, "contribution-b", 2)
        uow.population.create_initial_aggregate(
            _revision("aggregate-1", daily_id, number=1, quantity=2),
            memberships={
                "contribution-a:1": "additive",
                "contribution-b:1": "pending",
            },
        )
        uow.population.select_canonical_daily_record(
            flock_id=flock_id,
            reporting_date=date(2026, 1, 2),
            daily_record_id=daily_id,
            timezone_setting_id="tz-1",
            period_start_utc=UTC_PERIOD_START,
        )
        _add_contribution(uow, daily_id, "contribution-c", 3)
        uow.population.append_aggregate(
            _revision(
                "aggregate-2", daily_id, number=2, quantity=5, previous="aggregate-1"
            ),
            expected_revision_id="aggregate-1",
            memberships={
                "contribution-a:1": "additive",
                "contribution-b:1": "pending",
                "contribution-c:1": "additive",
            },
        )
        assert (
            uow.connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 5
        )
        assert (
            uow.connection.execute(
                "SELECT revision_id FROM daily_record_mortality_current "
                "WHERE daily_record_id = ?",
                (daily_id,),
            ).fetchone()[0]
            == "aggregate-2"
        )
        assert (
            uow.connection.execute(
                "SELECT status FROM population_projection_write_intents "
                "WHERE aggregate_revision_id = 'aggregate-2'"
            ).fetchone()[0]
            == "consumed"
        )
        retry_revision = _revision(
            "aggregate-2", daily_id, number=2, quantity=5, previous="aggregate-1"
        )
        retry_memberships = {
            "contribution-a:1": "additive",
            "contribution-b:1": "pending",
            "contribution-c:1": "additive",
        }
        assert (
            uow.population.append_aggregate(
                retry_revision,
                expected_revision_id="aggregate-1",
                memberships=retry_memberships,
            )
            == "aggregate-2"
        )
        with pytest.raises(ValueError, match="retry conflicts"):
            uow.population.append_aggregate(
                retry_revision,
                expected_revision_id="aggregate-1",
                memberships={**retry_memberships, "contribution-b:1": "excluded"},
            )


def test_canonical_daily_record_requires_explicit_stable_selection(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        duplicate_id = connection.execute(
            "INSERT INTO daily_records (flock_id, record_date) "
            "VALUES (?, '2026-01-02')",
            (flock_id,),
        ).lastrowid
    with UnitOfWork() as uow:
        assert (
            uow.population.select_canonical_daily_record(
                flock_id=flock_id,
                reporting_date=date(2026, 1, 2),
                daily_record_id=daily_id,
                timezone_setting_id="tz-1",
                period_start_utc=UTC_PERIOD_START,
            )
            == daily_id
        )
        with pytest.raises(ValueError, match="different canonical"):
            uow.population.select_canonical_daily_record(
                flock_id=flock_id,
                reporting_date=date(2026, 1, 2),
                daily_record_id=duplicate_id,
                timezone_setting_id="tz-1",
                period_start_utc=UTC_PERIOD_START,
            )


def test_opening_evidence_count_observation_and_event_are_distinct(
    tmp_path, monkeypatch
):
    _, farm_id, flock_id, _ = _ready_db(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        observed_flock_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Observed flock', 'Chicken', 90)""",
            (farm_id,),
        ).lastrowid
    with UnitOfWork() as uow:
        observation = PopulationCountObservation(
            observation_id="count-1",
            flock_id=observed_flock_id,
            status=PopulationObservationStatus.OBSERVED,
            count=90,
            observed_at=UTC_START,
            recorded_at=UTC_RECORDED,
            source_type="manual_entry",
            method="direct count",
        )
        uow.population.create_count_observation(observation)
        basis = PopulationOpeningBasis(
            opening_id="opening-observed",
            flock_id=observed_flock_id,
            opening_population=90,
            basis_type=PopulationOpeningBasisType.OBSERVED_COUNT,
            effective_at=UTC_START,
            recorded_at=UTC_RECORDED,
            source_type="manual_entry",
            source_record_ids=("count-1",),
            product_owner_approval_reference="decision-ref",
        )
        uow.population_openings.create(
            basis,
            timezone_setting_id="tz-1",
            source_kinds={"count-1": "population_count_observation"},
        )
        event = PopulationEvent(
            event_id="placement-1",
            flock_id=observed_flock_id,
            kind=PopulationEventKind.INITIAL_PLACEMENT,
            quantity=90,
            reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
            effective_at=UTC_START,
            recorded_at=UTC_RECORDED,
            source_type="supplier_record",
            source_reference="batch-1",
        )
        uow.population.create_event(event)
        assert (
            uow.connection.execute(
                "SELECT count FROM population_count_observations "
                "WHERE observation_id = 'count-1'"
            ).fetchone()[0]
            == 90
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE event_kind = 'initial_placement'"
            ).fetchone()[0]
            == 1
        )
        assert (
            uow.connection.execute(
                "SELECT flock_id FROM population_events WHERE event_id = 'placement-1'"
            ).fetchone()[0]
            == observed_flock_id
        )


def test_transfer_posting_is_paired_idempotent_and_same_farm(tmp_path, monkeypatch):
    _, farm_id, source_id, _ = _ready_db(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        destination_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Destination', 'Chicken', 20)""",
            (farm_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO population_opening_bases (
                   opening_id, flock_id, timezone_setting_id, opening_population,
                   basis_type, effective_at, recorded_at, source_type,
                   known_limitations, actor_attribution
               ) VALUES ('opening-dest', ?, 'tz-1', 0, 'new_flock_zero', ?, ?,
                         'manual_entry', '[]', 'self_reported')""",
            (
                destination_id,
                "2026-01-01T00:00:00.000000Z",
                "2026-01-01T00:00:00.000000Z",
            ),
        )
    with UnitOfWork() as uow:
        transfer_id = uow.population.post_transfer(
            transfer_id="transfer-1",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=4,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="farm_dispatch",
            actor_attribution="self_reported",
            idempotency_key="transfer-key-1",
            out_event_id="transfer-1:out",
            in_event_id="transfer-1:in",
        )
        assert (
            uow.population.post_transfer(
                transfer_id="other-id",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=4,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="transfer-key-1",
                out_event_id="transfer-1:out",
                in_event_id="transfer-1:in",
            )
            == transfer_id
        )
        assert (
            uow.population.post_transfer(
                transfer_id="other-id",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=4,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED.astimezone(timezone(timedelta(hours=-8))),
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="transfer-key-1",
                out_event_id="transfer-1:out",
                in_event_id="transfer-1:in",
            )
            == transfer_id
        )
        for changed_ids in (
            {"out_event_id": "other-out"},
            {"in_event_id": "other-in"},
        ):
            with pytest.raises(ValueError, match="payload mismatch"):
                uow.population.post_transfer(
                    transfer_id="other-id",
                    source_flock_id=source_id,
                    destination_flock_id=destination_id,
                    quantity=4,
                    effective_at=UTC_RECORDED,
                    recorded_at=UTC_RECORDED,
                    source_type="farm_dispatch",
                    actor_attribution="self_reported",
                    idempotency_key="transfer-key-1",
                    out_event_id=changed_ids.get("out_event_id", "transfer-1:out"),
                    in_event_id=changed_ids.get("in_event_id", "transfer-1:in"),
                )
        with pytest.raises(ValueError, match="payload mismatch"):
            uow.population.post_transfer(
                transfer_id="other-id",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=4,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED + timedelta(seconds=1),
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="transfer-key-1",
                out_event_id="transfer-1:out",
                in_event_id="transfer-1:in",
            )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events WHERE transfer_id = ?",
                (transfer_id,),
            ).fetchone()[0]
            == 2
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_transfer_postings "
                "WHERE transfer_id = ?",
                (transfer_id,),
            ).fetchone()[0]
            == 1
        )
        generated_transfer = uow.population.post_transfer(
            transfer_id="generated-transfer-1",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=1,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="farm_dispatch",
            actor_attribution="self_reported",
            idempotency_key="generated-transfer-key",
        )
        assert generated_transfer == "generated-transfer-1"
        assert (
            uow.population.post_transfer(
                transfer_id="generated-transfer-2",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=1,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="generated-transfer-key",
            )
            == generated_transfer
        )
        assert tuple(
            row[0]
            for row in uow.connection.execute(
                "SELECT event_id FROM population_events WHERE transfer_id = ? "
                "ORDER BY event_kind",
                (generated_transfer,),
            ).fetchall()
        ) == ("generated-transfer-1:in", "generated-transfer-1:out")
        uow.population.create_correction_request(
            request_id="transfer-request",
            target_transfer_id=transfer_id,
            target_snapshot="paired transfer header and legs",
            proposed_payload={
                "version": 1,
                "operation": "transfer_cancellation",
                "target_transfer_id": transfer_id,
                "target_out_event_id": "transfer-1:out",
                "target_in_event_id": "transfer-1:in",
                "reversal_out_event_id": "transfer-reversal-out",
                "reversal_in_event_id": "transfer-reversal-in",
            },
            correction_reason="Cancel transfer",
            requested_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            requester_attribution="self_reported",
        )
        uow.population.record_correction_decision(
            decision_id="transfer-decision",
            request_id="transfer-request",
            outcome="approved",
            decision_reason="Reviewed cancellation",
            decision_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            decider_attribution="self_reported",
        )
        uow.population.complete_transfer_correction(
            decision_id="transfer-decision",
            reversal_out_event=PopulationEvent(
                event_id="transfer-reversal-out",
                flock_id=source_id,
                kind=PopulationEventKind.REVERSAL,
                quantity=4,
                reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="correction",
                reason="Cancel transfer",
                reversal_of_event_id="transfer-1:out",
            ),
            reversal_in_event=PopulationEvent(
                event_id="transfer-reversal-in",
                flock_id=destination_id,
                kind=PopulationEventKind.REVERSAL,
                quantity=4,
                reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="correction",
                reason="Cancel transfer",
                reversal_of_event_id="transfer-1:in",
            ),
            recorded_at=UTC_RECORDED,
            actor_attribution="self_reported",
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers "
                "WHERE decision_id = 'transfer-decision'"
            ).fetchone()[0]
            == 1
        )


def test_transfer_retry_preserves_explicit_outflow_and_generated_inflow(
    tmp_path, monkeypatch
):
    source_id, destination_id = _ready_transfer_pair(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        original = uow.population.post_transfer(
            transfer_id="mixed-out-original",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=2,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="farm_dispatch",
            actor_attribution="self_reported",
            idempotency_key="mixed-out-key",
            out_event_id="supplied-outflow",
        )
        assert (
            uow.population.post_transfer(
                transfer_id="mixed-out-retry",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=2,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="mixed-out-key",
                out_event_id="supplied-outflow",
            )
            == original
        )
        with pytest.raises(ValueError, match="payload mismatch"):
            uow.population.post_transfer(
                transfer_id="mixed-out-retry",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=2,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="mixed-out-key",
                out_event_id="changed-outflow",
            )
        assert tuple(
            row[0]
            for row in uow.connection.execute(
                "SELECT event_id FROM population_events WHERE transfer_id = ? "
                "ORDER BY event_kind",
                (original,),
            ).fetchall()
        ) == ("mixed-out-original:in", "supplied-outflow")
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_transfers "
                "WHERE idempotency_key = 'mixed-out-key'"
            ).fetchone()[0]
            == 1
        )


def test_transfer_retry_preserves_generated_outflow_and_explicit_inflow(
    tmp_path, monkeypatch
):
    source_id, destination_id = _ready_transfer_pair(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        original = uow.population.post_transfer(
            transfer_id="mixed-in-original",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=2,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="farm_dispatch",
            actor_attribution="self_reported",
            idempotency_key="mixed-in-key",
            in_event_id="supplied-inflow",
        )
        assert (
            uow.population.post_transfer(
                transfer_id="mixed-in-retry",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=2,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="mixed-in-key",
                in_event_id="supplied-inflow",
            )
            == original
        )
        with pytest.raises(ValueError, match="payload mismatch"):
            uow.population.post_transfer(
                transfer_id="mixed-in-retry",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=2,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                idempotency_key="mixed-in-key",
                in_event_id="changed-inflow",
            )
        assert tuple(
            (row["event_kind"], row["event_id"])
            for row in uow.connection.execute(
                "SELECT event_kind, event_id FROM population_events "
                "WHERE transfer_id = ? ORDER BY event_kind",
                (original,),
            ).fetchall()
        ) == (
            ("transfer_in", "supplied-inflow"),
            ("transfer_out", "mixed-in-original:out"),
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_transfers "
                "WHERE idempotency_key = 'mixed-in-key'"
            ).fetchone()[0]
            == 1
        )


def test_transfer_retry_identity_includes_correction_decision(tmp_path, monkeypatch):
    source_id, destination_id = _ready_transfer_pair(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        original = uow.population.post_transfer(
            transfer_id="decision-target-transfer",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=3,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="farm_dispatch",
            actor_attribution="self_reported",
        )
        for suffix in ("a", "b"):
            request_id = f"decision-retry-request-{suffix}"
            uow.population.create_correction_request(
                request_id=request_id,
                target_transfer_id=original,
                target_snapshot="transfer header and both legs",
                proposed_payload={
                    "version": 1,
                    "operation": "transfer_cancellation",
                    "target_transfer_id": original,
                    "target_out_event_id": f"{original}:out",
                    "target_in_event_id": f"{original}:in",
                    "reversal_out_event_id": f"reversal-out-{suffix}",
                    "reversal_in_event_id": f"reversal-in-{suffix}",
                },
                correction_reason="Review transfer correction retry identity",
                requested_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                requester_attribution="self_reported",
            )
            uow.population.record_correction_decision(
                decision_id=f"decision-retry-{suffix}",
                request_id=request_id,
                outcome="approved",
                decision_reason="Reviewed transfer correction request",
                decision_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                decider_attribution="self_reported",
            )

        replacement = {
            "transfer_id": "decision-bound-replacement",
            "source_flock_id": source_id,
            "destination_flock_id": destination_id,
            "quantity": 2,
            "effective_at": UTC_RECORDED,
            "source_type": "farm_dispatch",
        }
        first = uow.population.post_transfer(
            **replacement,
            recorded_at=UTC_RECORDED,
            actor_attribution="self_reported",
            idempotency_key="decision-bound-retry-key",
            correction_decision_id="decision-retry-a",
        )
        assert (
            uow.population.post_transfer(
                **{**replacement, "transfer_id": "decision-bound-retry-id"},
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                idempotency_key="decision-bound-retry-key",
                correction_decision_id="decision-retry-a",
            )
            == first
        )
        for decision_id in ("decision-retry-b", None):
            with pytest.raises(ValueError, match="payload mismatch"):
                uow.population.post_transfer(
                    **{**replacement, "transfer_id": "decision-bound-retry-id"},
                    recorded_at=UTC_RECORDED,
                    actor_attribution="self_reported",
                    idempotency_key="decision-bound-retry-key",
                    correction_decision_id=decision_id,
                )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_transfers "
                "WHERE idempotency_key = 'decision-bound-retry-key'"
            ).fetchone()[0]
            == 1
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events WHERE transfer_id = ?",
                (first,),
            ).fetchone()[0]
            == 2
        )


def test_transfer_posting_failure_rolls_back_header_and_both_legs(
    tmp_path, monkeypatch
):
    _, farm_id, source_id, _ = _ready_db(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        destination_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Destination', 'Chicken', 20)""",
            (farm_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO population_opening_bases (
                   opening_id, flock_id, timezone_setting_id, opening_population,
                   basis_type, effective_at, recorded_at, source_type,
                   known_limitations, actor_attribution
               ) VALUES ('opening-dest', ?, 'tz-1', 0, 'new_flock_zero', ?, ?,
                         'manual_entry', '[]', 'self_reported')""",
            (
                destination_id,
                "2026-01-01T00:00:00.000000Z",
                "2026-01-01T00:00:00.000000Z",
            ),
        )
    with UnitOfWork() as uow:
        with pytest.raises(sqlite3.IntegrityError):
            uow.population.post_transfer(
                transfer_id="transfer-fail",
                source_flock_id=source_id,
                destination_flock_id=destination_id,
                quantity=4,
                effective_at=UTC_RECORDED,
                recorded_at=UTC_RECORDED,
                source_type="farm_dispatch",
                actor_attribution="self_reported",
                out_event_id="duplicate-event-id",
                in_event_id="duplicate-event-id",
            )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_transfers "
                "WHERE transfer_id = 'transfer-fail'"
            ).fetchone()[0]
            == 0
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE event_id = 'duplicate-event-id'"
            ).fetchone()[0]
            == 0
        )


def test_repository_transfer_correction_posts_optional_replacement_pair(
    tmp_path, monkeypatch
):
    _, farm_id, source_id, _ = _ready_db(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        destination_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Destination', 'Chicken', 20)""",
            (farm_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO population_opening_bases (
                   opening_id, flock_id, timezone_setting_id, opening_population,
                   basis_type, effective_at, recorded_at, source_type,
                   known_limitations, actor_attribution
               ) VALUES ('replacement-opening', ?, 'tz-1', 0, 'new_flock_zero',
                         ?, ?, 'manual_entry', '[]', 'self_reported')""",
            (
                destination_id,
                "2026-01-01T00:00:00.000000Z",
                "2026-01-01T00:00:00.000000Z",
            ),
        )
    replacement_at = datetime(2026, 1, 1, microsecond=1, tzinfo=UTC)
    replacement = {
        "transfer_id": "transfer-replacement",
        "out_event_id": "transfer-replacement:out",
        "in_event_id": "transfer-replacement:in",
        "quantity": 2,
        "effective_at": replacement_at,
    }
    with UnitOfWork() as uow:
        uow.population.post_transfer(
            transfer_id="transfer-source",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=4,
            effective_at=UTC_START,
            recorded_at=UTC_RECORDED,
            source_type="farm_dispatch",
            actor_attribution="self_reported",
        )
        uow.population.create_correction_request(
            request_id="transfer-replacement-request",
            target_transfer_id="transfer-source",
            target_snapshot="transfer header with both legs",
            proposed_payload={
                "version": 1,
                "operation": "transfer_replacement",
                "target_transfer_id": "transfer-source",
                "target_out_event_id": "transfer-source:out",
                "target_in_event_id": "transfer-source:in",
                "reversal_out_event_id": "transfer-reversal-out",
                "reversal_in_event_id": "transfer-reversal-in",
                "replacement_transfer_id": "transfer-replacement",
                "replacement_out_event_id": "transfer-replacement:out",
                "replacement_in_event_id": "transfer-replacement:in",
                "replacement": {
                    "source_flock_id": source_id,
                    "destination_flock_id": destination_id,
                    "quantity": 2,
                    "effective_at": "2026-01-01T00:00:00.000001Z",
                },
            },
            correction_reason="Replace with corrected quantity",
            requested_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            requester_attribution="self_reported",
        )
        uow.population.record_correction_decision(
            decision_id="transfer-replacement-decision",
            request_id="transfer-replacement-request",
            outcome="approved",
            decision_reason="Reviewed dispatch evidence",
            decision_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            decider_attribution="self_reported",
        )
        reversal_out = PopulationEvent(
            event_id="transfer-reversal-out",
            flock_id=source_id,
            kind=PopulationEventKind.REVERSAL,
            quantity=4,
            reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
            effective_at=UTC_START,
            recorded_at=UTC_RECORDED,
            source_type="correction",
            reason="Correct paired transfer outflow",
            reversal_of_event_id="transfer-source:out",
        )
        reversal_in = PopulationEvent(
            event_id="transfer-reversal-in",
            flock_id=destination_id,
            kind=PopulationEventKind.REVERSAL,
            quantity=4,
            reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
            effective_at=UTC_START,
            recorded_at=UTC_RECORDED,
            source_type="correction",
            reason="Correct paired transfer inflow",
            reversal_of_event_id="transfer-source:in",
        )
        uow.population.complete_transfer_correction(
            decision_id="transfer-replacement-decision",
            reversal_out_event=reversal_out,
            reversal_in_event=reversal_in,
            recorded_at=UTC_RECORDED,
            actor_attribution="self_reported",
            replacement_transfer=replacement,
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_transfer_postings "
                "WHERE transfer_id = 'transfer-replacement'"
            ).fetchone()[0]
            == 1
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events WHERE transfer_id = "
                "'transfer-replacement'"
            ).fetchone()[0]
            == 2
        )
        assert (
            uow.connection.execute(
                "SELECT effect_count FROM population_correction_completion_markers "
                "WHERE decision_id = 'transfer-replacement-decision'"
            ).fetchone()[0]
            == 4
        )
        assert (
            uow.population.complete_transfer_correction(
                decision_id="transfer-replacement-decision",
                reversal_out_event=reversal_out,
                reversal_in_event=reversal_in,
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                replacement_transfer=replacement,
            )
            == "transfer-replacement-decision"
        )
        with pytest.raises(ValueError, match="retry payload differs"):
            uow.population.complete_transfer_correction(
                decision_id="transfer-replacement-decision",
                reversal_out_event=reversal_out,
                reversal_in_event=reversal_in,
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                replacement_transfer={**replacement, "quantity": 3},
            )


def _event_correction_payload(flock_id: int, quantity: int) -> dict:
    return {
        "version": 1,
        "operation": "event_correction",
        "target_event_id": "sale-original",
        "reversal_event_id": "sale-reversal",
        "replacement_event_id": "sale-replacement",
        "replacement": {
            "event_kind": "sale",
            "flock_id": flock_id,
            "quantity": quantity,
            "reporting_precision": "exact_instant",
            "effective_at": "2026-01-03T12:00:00.000000Z",
            "effective_period_start": None,
            "effective_period_end": None,
            "reporting_date": None,
            "reporting_timezone": None,
            "adjustment_direction": None,
            "reason": "Corrected sale",
        },
    }


def _create_sale_correction(uow, flock_id: int, *, expected_quantity: int = 7):
    original = PopulationEvent(
        event_id="sale-original",
        flock_id=flock_id,
        kind=PopulationEventKind.SALE,
        quantity=4,
        reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
        effective_at=UTC_RECORDED,
        recorded_at=UTC_RECORDED,
        source_type="dispatch",
    )
    uow.population.create_event(original)
    uow.population.create_correction_request(
        request_id="sale-request",
        target_population_event_id="sale-original",
        target_snapshot="sale-original revision 1",
        proposed_payload=_event_correction_payload(flock_id, expected_quantity),
        correction_reason="Correct quantity",
        requested_at=UTC_RECORDED,
        recorded_at=UTC_RECORDED,
        requester_attribution="self_reported",
    )
    uow.population.record_correction_decision(
        decision_id="sale-decision",
        request_id="sale-request",
        outcome="approved",
        decision_reason="Verified source document",
        decision_at=UTC_RECORDED,
        recorded_at=UTC_RECORDED,
        decider_attribution="self_reported",
    )
    replacement = PopulationEvent(
        event_id="sale-replacement",
        flock_id=flock_id,
        kind=PopulationEventKind.SALE,
        quantity=7,
        reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
        effective_at=UTC_RECORDED,
        recorded_at=UTC_RECORDED,
        source_type="dispatch",
        reason="Corrected sale",
    )
    return replacement


def test_event_correction_is_atomic_and_preserves_original(tmp_path, monkeypatch):
    _, _, flock_id, _ = _ready_db(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        replacement = _create_sale_correction(uow, flock_id)
        uow.population.complete_event_correction(
            decision_id="sale-decision",
            reversal_event_id="sale-reversal",
            replacement=replacement,
            recorded_at=UTC_RECORDED,
            actor_attribution="self_reported",
        )
        assert (
            uow.connection.execute(
                "SELECT quantity FROM population_events "
                "WHERE event_id = 'sale-original'"
            ).fetchone()[0]
            == 4
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_effects "
                "WHERE decision_id = 'sale-decision'"
            ).fetchone()[0]
            == 2
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers "
                "WHERE decision_id = 'sale-decision'"
            ).fetchone()[0]
            == 1
        )
        assert (
            uow.population.complete_event_correction(
                decision_id="sale-decision",
                reversal_event_id="sale-reversal",
                replacement=replacement,
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
            )
            == "sale-decision"
        )
        with pytest.raises(ValueError, match="retry payload differs"):
            uow.population.complete_event_correction(
                decision_id="sale-decision",
                reversal_event_id="sale-reversal",
                replacement=replace(replacement, quantity=8),
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
            )


def test_event_idempotency_ignores_retry_generated_id_but_checks_provenance(
    tmp_path, monkeypatch
):
    _, _, flock_id, _ = _ready_db(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        original = PopulationEvent(
            event_id="generated-event-1",
            flock_id=flock_id,
            kind=PopulationEventKind.SALE,
            quantity=4,
            reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="dispatch",
            source_reference="order-1",
            actor_id="actor-1",
            idempotency_key="sale-key",
        )
        retry = PopulationEvent(
            event_id="generated-event-2",
            flock_id=flock_id,
            kind=PopulationEventKind.SALE,
            quantity=4,
            reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="dispatch",
            source_reference="order-1",
            actor_id="actor-1",
            idempotency_key="sale-key",
        )
        assert uow.population.create_event(original) == "generated-event-1"
        assert uow.population.create_event(retry) == "generated-event-1"
        assert (
            uow.population.create_event(
                replace(
                    retry,
                    event_id="generated-event-timezone-retry",
                    recorded_at=UTC_RECORDED.astimezone(timezone(timedelta(hours=-8))),
                )
            )
            == "generated-event-1"
        )
        with pytest.raises(ValueError, match="payload mismatch"):
            uow.population.create_event(
                replace(
                    retry,
                    event_id="generated-event-changed-time",
                    recorded_at=UTC_RECORDED + timedelta(seconds=1),
                )
            )
        changed_actor = PopulationEvent(
            event_id="generated-event-3",
            flock_id=flock_id,
            kind=PopulationEventKind.SALE,
            quantity=4,
            reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
            effective_at=UTC_RECORDED,
            recorded_at=UTC_RECORDED,
            source_type="dispatch",
            source_reference="order-1",
            actor_id="actor-2",
            idempotency_key="sale-key",
        )
        with pytest.raises(ValueError, match="payload mismatch"):
            uow.population.create_event(changed_actor)


def test_event_correction_failure_rolls_back_all_partial_effects(tmp_path, monkeypatch):
    _, _, flock_id, _ = _ready_db(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        replacement = _create_sale_correction(uow, flock_id, expected_quantity=6)
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            uow.population.complete_event_correction(
                decision_id="sale-decision",
                reversal_event_id="sale-reversal",
                replacement=replacement,
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
            )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE event_id = 'sale-reversal'"
            ).fetchone()[0]
            == 0
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_effects "
                "WHERE decision_id = 'sale-decision'"
            ).fetchone()[0]
            == 0
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers "
                "WHERE decision_id = 'sale-decision'"
            ).fetchone()[0]
            == 0
        )


def _prepare_mortality_correction(uow, flock_id: int, daily_id: int, *, linked: bool):
    _add_contribution(uow, daily_id, "mortality-contribution", 2)
    uow.population.create_initial_aggregate(
        _revision("mortality-aggregate-1", daily_id, number=1, quantity=2),
        memberships={"mortality-contribution:1": "additive"},
    )
    uow.population.select_canonical_daily_record(
        flock_id=flock_id,
        reporting_date=date(2026, 1, 2),
        daily_record_id=daily_id,
        timezone_setting_id="tz-1",
        period_start_utc=UTC_PERIOD_START,
    )
    if linked:
        original_event = PopulationEvent(
            event_id="mortality-event-old",
            flock_id=flock_id,
            kind=PopulationEventKind.MORTALITY,
            quantity=2,
            reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
            effective_period_start=UTC_PERIOD_START,
            effective_period_end=UTC_PERIOD_END,
            reporting_date=date(2026, 1, 2),
            reporting_timezone="UTC",
            recorded_at=UTC_RECORDED,
            source_type="daily_report",
            daily_record_id=daily_id,
            mortality_revision_id="mortality-aggregate-1",
        )
        uow.population.create_event(
            original_event,
            canonical_contribution_revision_id="mortality-contribution:1",
            canonical_aggregate_revision_id="mortality-aggregate-1",
        )
    new_quantity = 3 if linked else 0
    uow.population.stage_mortality_correction_aggregate(
        _revision(
            "mortality-aggregate-2",
            daily_id,
            number=2,
            quantity=new_quantity,
            previous="mortality-aggregate-1",
        ),
        expected_revision_id="mortality-aggregate-1",
        memberships={"mortality-contribution:2": "additive"},
    )
    payload = {
        "version": 1,
        "operation": "mortality_correction",
        "target_aggregate_revision_id": "mortality-aggregate-1",
        "target_contribution_revision_id": "mortality-contribution:1",
        "replacement_contribution_revision_id": "mortality-contribution:2",
        "replacement_quantity": new_quantity,
        "replacement_aggregate_revision_id": "mortality-aggregate-2",
        "replacement_aggregate_total": new_quantity,
        "aggregation_policy_version": POLICY_VERSION,
        "aggregation_policy_hash": POLICY_DEFINITION_HASH,
        "membership_manifest_hash": membership_manifest_hash(
            {"mortality-contribution:2": "additive"}
        ),
        "old_event_id": "mortality-event-old" if linked else None,
        "reversal_event_id": "mortality-event-reversal" if linked else None,
        "replacement_event_id": "mortality-event-new" if linked else None,
    }
    uow.population.create_correction_request(
        request_id="mortality-request",
        target_mortality_revision_id="mortality-aggregate-1",
        target_snapshot="aggregate and contribution head 1",
        proposed_payload=payload,
        correction_reason="Correct source report",
        requested_at=UTC_RECORDED,
        recorded_at=UTC_RECORDED,
        requester_attribution="self_reported",
    )
    uow.population.record_correction_decision(
        decision_id="mortality-decision",
        request_id="mortality-request",
        outcome="approved",
        decision_reason="Reviewed source report",
        decision_at=UTC_RECORDED,
        recorded_at=UTC_RECORDED,
        decider_attribution="self_reported",
        old_mortality_revision_id="mortality-aggregate-1",
        new_mortality_revision_id="mortality-aggregate-2",
    )
    replacement = None
    if linked:
        replacement = PopulationEvent(
            event_id="mortality-event-new",
            flock_id=flock_id,
            kind=PopulationEventKind.MORTALITY,
            quantity=3,
            reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
            effective_period_start=UTC_PERIOD_START,
            effective_period_end=UTC_PERIOD_END,
            reporting_date=date(2026, 1, 2),
            reporting_timezone="UTC",
            recorded_at=UTC_RECORDED,
            source_type="daily_report",
            daily_record_id=daily_id,
            mortality_revision_id="mortality-aggregate-2",
        )
    return replacement


def _append_approved_test_revision(uow, **overrides):
    command = {
        "contribution_id": "mortality-contribution",
        "expected_revision_id": "mortality-contribution:1",
        "revision_id": "mortality-contribution:2",
        "status": "reported",
        "reported_quantity": 3,
        "recorded_at": UTC_RECORDED,
        "actor_attribution": "self_reported",
        "source_reference": "corrected-report",
        "actor_id": "operator-1",
        "correction_decision_id": "mortality-decision",
    }
    command.update(overrides)
    return uow.mortality_contributions.append_revision(**command)


def test_append_revision_identical_retry_preserves_one_exact_revision(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        _prepare_mortality_correction(uow, flock_id, daily_id, linked=True)
        first = _append_approved_test_revision(uow)
        retry = _append_approved_test_revision(uow)
        assert retry == first == "mortality-contribution:2"
        rows = uow.connection.execute(
            """SELECT revision_id, revision_number, status, reported_quantity,
                      recorded_at, source_reference, actor_id, actor_attribution,
                      previous_revision_id, correction_decision_id
               FROM daily_mortality_contribution_revisions
               WHERE revision_id = 'mortality-contribution:2'"""
        ).fetchall()
        assert len(rows) == 1
        assert tuple(rows[0]) == (
            "mortality-contribution:2",
            2,
            "reported",
            3,
            "2026-01-03T12:00:00.000000Z",
            "corrected-report",
            "operator-1",
            "self_reported",
            "mortality-contribution:1",
            "mortality-decision",
        )


@pytest.mark.parametrize(
    "changed_command",
    [
        {"reported_quantity": 4},
        {"source_reference": "different-source"},
        {"actor_attribution": "imported"},
        {"actor_id": "different-operator"},
        {"recorded_at": UTC_RECORDED + timedelta(seconds=1)},
    ],
)
def test_append_revision_rejects_conflicting_retry_without_duplicate(
    tmp_path, monkeypatch, changed_command
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        _prepare_mortality_correction(uow, flock_id, daily_id, linked=True)
        _append_approved_test_revision(uow)
        with pytest.raises(ValueError, match="different history"):
            _append_approved_test_revision(uow, **changed_command)
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM daily_mortality_contribution_revisions "
                "WHERE revision_id = 'mortality-contribution:2'"
            ).fetchone()[0]
            == 1
        )


def test_mortality_correction_atomically_updates_sources_pointer_projection_and_event(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        replacement = _prepare_mortality_correction(
            uow, flock_id, daily_id, linked=True
        )
        uow.population.complete_mortality_correction(
            decision_id="mortality-decision",
            contribution_id="mortality-contribution",
            expected_contribution_revision_id="mortality-contribution:1",
            successor_revision_id="mortality-contribution:2",
            successor_status="reported",
            successor_quantity=3,
            source_reference="corrected-report",
            recorded_at=UTC_RECORDED,
            actor_attribution="self_reported",
            memberships={"mortality-contribution:2": "additive"},
            reversal_event_id="mortality-event-reversal",
            replacement_event=replacement,
        )
        assert (
            uow.connection.execute(
                "SELECT revision_id FROM daily_mortality_contribution_current "
                "WHERE contribution_id = 'mortality-contribution'"
            ).fetchone()[0]
            == "mortality-contribution:2"
        )
        assert (
            uow.connection.execute(
                "SELECT revision_id FROM daily_record_mortality_current "
                "WHERE daily_record_id = ?",
                (daily_id,),
            ).fetchone()[0]
            == "mortality-aggregate-2"
        )
        assert (
            uow.connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 3
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers "
                "WHERE decision_id = 'mortality-decision'"
            ).fetchone()[0]
            == 1
        )
        assert (
            uow.population.complete_mortality_correction(
                decision_id="mortality-decision",
                contribution_id="mortality-contribution",
                expected_contribution_revision_id="mortality-contribution:1",
                successor_revision_id="mortality-contribution:2",
                successor_status="reported",
                successor_quantity=3,
                source_reference="corrected-report",
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                memberships={"mortality-contribution:2": "additive"},
                reversal_event_id="mortality-event-reversal",
                replacement_event=replacement,
            )
            == "mortality-decision"
        )
        with pytest.raises(ValueError, match="retry payload differs"):
            uow.population.complete_mortality_correction(
                decision_id="mortality-decision",
                contribution_id="mortality-contribution",
                expected_contribution_revision_id="mortality-contribution:1",
                successor_revision_id="mortality-contribution:2",
                successor_status="reported",
                successor_quantity=3,
                source_reference="different-source",
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                memberships={"mortality-contribution:2": "additive"},
                reversal_event_id="mortality-event-reversal",
                replacement_event=replacement,
            )


def test_zero_quantity_unlinked_mortality_correction_creates_no_event(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        _prepare_mortality_correction(uow, flock_id, daily_id, linked=False)
        uow.population.complete_mortality_correction(
            decision_id="mortality-decision",
            contribution_id="mortality-contribution",
            expected_contribution_revision_id="mortality-contribution:1",
            successor_revision_id="mortality-contribution:2",
            successor_status="reported",
            successor_quantity=0,
            source_reference="corrected-zero-report",
            recorded_at=UTC_RECORDED,
            actor_attribution="self_reported",
            memberships={"mortality-contribution:2": "additive"},
            reversal_event_id="unused-no-event",
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE event_id LIKE 'mortality-event-%'"
            ).fetchone()[0]
            == 0
        )
        assert (
            uow.connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 0
        )


def test_mortality_correction_failure_rolls_back_pointer_projection_and_effects(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        replacement = _prepare_mortality_correction(
            uow, flock_id, daily_id, linked=True
        )
        wrong_replacement = PopulationEvent(
            event_id=replacement.event_id,
            flock_id=flock_id,
            kind=PopulationEventKind.MORTALITY,
            quantity=4,
            reporting_precision=PopulationReportingPrecision.REPORTING_PERIOD,
            effective_period_start=UTC_PERIOD_START,
            effective_period_end=UTC_PERIOD_END,
            reporting_date=date(2026, 1, 2),
            reporting_timezone="UTC",
            recorded_at=UTC_RECORDED,
            source_type="daily_report",
            daily_record_id=daily_id,
            mortality_revision_id="mortality-aggregate-2",
        )
        with pytest.raises(sqlite3.IntegrityError):
            uow.population.complete_mortality_correction(
                decision_id="mortality-decision",
                contribution_id="mortality-contribution",
                expected_contribution_revision_id="mortality-contribution:1",
                successor_revision_id="mortality-contribution:2",
                successor_status="reported",
                successor_quantity=3,
                source_reference="corrected-report",
                recorded_at=UTC_RECORDED,
                actor_attribution="self_reported",
                memberships={"mortality-contribution:2": "additive"},
                reversal_event_id="mortality-event-reversal",
                replacement_event=wrong_replacement,
            )
        assert (
            uow.connection.execute(
                "SELECT revision_id FROM daily_record_mortality_current "
                "WHERE daily_record_id = ?",
                (daily_id,),
            ).fetchone()[0]
            == "mortality-aggregate-1"
        )
        assert (
            uow.connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 2
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM daily_mortality_contribution_revisions "
                "WHERE revision_id = 'mortality-contribution:2'"
            ).fetchone()[0]
            == 0
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )


def test_daily_record_selection_and_legacy_record_fields_remain_available(
    tmp_path, monkeypatch
):
    _, _, flock_id, daily_id = _ready_db(tmp_path, monkeypatch)
    with UnitOfWork() as uow:
        new_id = uow.daily_records.create(
            DailyRecord(flock_id=flock_id, record_date="2026-01-02", mortality=1)
        )
        assert uow.daily_records.get_by_id(new_id)["mortality"] == 1
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM ledger_daily_record_keys WHERE flock_id = ?",
                (flock_id,),
            ).fetchone()[0]
            == 0
        )


def test_projection_intent_is_unique_consumed_or_invalidated(tmp_path, monkeypatch):
    _, _, _, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with UnitOfWork() as uow:
        _stage_projection_intent(uow, daily_id)
        with pytest.raises(sqlite3.IntegrityError):
            uow.connection.execute(
                """INSERT INTO population_projection_write_intents (
                       intent_id, daily_record_id, aggregate_revision_id,
                       expected_old_mortality, expected_mortality, status,
                       created_at
                   ) VALUES ('projection-intent-2', ?, 'projection-aggregate-2',
                             2, 2, 'pending', ?)""",
                (daily_id, "2026-01-03T12:00:00.000000Z"),
            )
        uow.population.invalidate_projection_intent(
            "projection-intent-1",
            invalidated_at=UTC_RECORDED,
            reason="Aggregate command was withdrawn",
        )
        assert (
            uow.connection.execute(
                "SELECT status FROM population_projection_write_intents "
                "WHERE intent_id = 'projection-intent-1'"
            ).fetchone()[0]
            == "invalidated"
        )
        assert (
            uow.connection.execute(
                "SELECT COUNT(*) FROM population_projection_write_intent_current"
            ).fetchone()[0]
            == 0
        )


def test_unit_of_work_rejects_and_rolls_back_unresolved_projection_intent(
    tmp_path, monkeypatch
):
    database_path, _, _, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with pytest.raises(RuntimeError, match="unresolved population projection"):
        with UnitOfWork() as uow:
            _stage_projection_intent(uow, daily_id)
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_projection_write_intents"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 2
        )
    assert database_path.exists()


def test_projection_intent_invalidation_is_rolled_back_with_unit_of_work(
    tmp_path, monkeypatch
):
    database_path, _, _, daily_id = _ready_db(tmp_path, monkeypatch, daily_mortality=2)
    with pytest.raises(RuntimeError, match="injected failure"):
        with UnitOfWork() as uow:
            _stage_projection_intent(uow, daily_id)
            uow.population.invalidate_projection_intent(
                "projection-intent-1",
                invalidated_at=UTC_RECORDED,
                reason="Withdrawn",
            )
            raise RuntimeError("injected failure")
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_projection_write_intents"
            ).fetchone()[0]
            == 0
        )
    assert database_path.exists()
