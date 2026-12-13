from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest
from app.database import PopulationCountObservation, PopulationObservationStatus
from app.database import connection as database_connection
from app.database.migrations.runner import migrate
from app.database.models import PopulationEventKind
from app.database.population_repositories import PopulationRepository
from app.services import PopulationApplicationService

RECORDED = datetime(2026, 2, 3, 12, tzinfo=UTC)
OBSERVED = datetime(2026, 2, 3, 10, tzinfo=UTC)


def _database(tmp_path, monkeypatch, *, second_farm: bool = False):
    database_path = tmp_path / "population-service.sqlite3"
    monkeypatch.setattr(database_connection, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database_connection, "DATABASE_PATH", database_path)
    database_connection.initialise_database()
    with database_connection.get_connection() as connection:
        migrate(connection)
        farm_id = connection.execute(
            "INSERT INTO farms (farm_name, farmer_name) VALUES ('Farm', 'Owner')"
        ).lastrowid
        source_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Source', 'Chicken', 100)""",
            (farm_id,),
        ).lastrowid
        destination_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Destination', 'Chicken', 50)""",
            (farm_id,),
        ).lastrowid
        other_farm_id = None
        other_flock_id = None
        if second_farm:
            other_farm_id = connection.execute(
                "INSERT INTO farms (farm_name, farmer_name) VALUES ('Other', 'Owner')"
            ).lastrowid
            other_flock_id = connection.execute(
                """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
                   VALUES (?, 'Other flock', 'Chicken', 20)""",
                (other_farm_id,),
            ).lastrowid
        daily_id = connection.execute(
            """INSERT INTO daily_records (flock_id, record_date, mortality)
               VALUES (?, '2026-02-03', 2)""",
            (source_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO farm_reporting_timezone_history (
                   timezone_setting_id, farm_id, timezone_name,
                   effective_from_utc, recorded_at_utc, source_type,
                   actor_attribution
               ) VALUES ('service-tz', ?, 'UTC', ?, ?, 'manual_entry',
                         'self_reported')""",
            (farm_id, "2026-01-01T00:00:00.000000Z", "2026-01-01T00:00:00.000000Z"),
        )
        for opening_id, flock_id in (
            ("service-opening-source", source_id),
            ("service-opening-destination", destination_id),
        ):
            connection.execute(
                """INSERT INTO population_opening_bases (
                       opening_id, flock_id, timezone_setting_id,
                       opening_population, basis_type, effective_at, recorded_at,
                       source_type, known_limitations, actor_attribution
                   ) VALUES (?, ?, 'service-tz', 0, 'new_flock_zero', ?, ?,
                             'manual_entry', '[]', 'self_reported')""",
                (
                    opening_id,
                    flock_id,
                    "2026-01-01T00:00:00.000000Z",
                    "2026-01-01T00:00:00.000000Z",
                ),
            )
    return database_path, source_id, destination_id, daily_id, other_flock_id


def _observation(flock_id: int, *, observation_id: str = "count-1", count=87):
    return PopulationCountObservation(
        observation_id=observation_id,
        flock_id=flock_id,
        status=PopulationObservationStatus.OBSERVED,
        count=count,
        observed_at=OBSERVED,
        recorded_at=RECORDED,
        source_type="manual_entry",
        method="direct_count",
        source_reference="field-book-7",
        actor_id="operator-1",
        coverage_limitations=("north_house",),
        evidence_reference="photo-1",
        notes="morning count",
    )


def test_record_count_observation_and_history_are_idempotent_and_provenanced(
    tmp_path, monkeypatch
):
    _, flock_id, _, daily_id, _ = _database(tmp_path, monkeypatch)
    service = PopulationApplicationService()
    observation = _observation(flock_id)

    assert service.record_count_observation(observation) == "count-1"
    assert service.record_count_observation(observation) == "count-1"
    history = service.get_count_observation_history(flock_id)
    assert len(history) == 1
    assert history[0]["count"] == 87
    assert history[0]["source_reference"] == "field-book-7"
    assert history[0]["actor_id"] == "operator-1"
    assert history[0]["actor_attribution"] == "self_reported"
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 2
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM population_events").fetchone()[0]
            == 0
        )


def test_count_observation_rejects_invalid_or_conflicting_retry(tmp_path, monkeypatch):
    _, flock_id, _, _, _ = _database(tmp_path, monkeypatch)
    service = PopulationApplicationService()
    service.record_count_observation(_observation(flock_id))

    with pytest.raises(ValueError, match="different content"):
        service.record_count_observation(_observation(flock_id, count=88))
    with pytest.raises(ValueError, match="does not exist"):
        service.record_count_observation(_observation(99999, observation_id="missing"))
    with pytest.raises(ValueError, match="positive integer"):
        service.get_count_observation_history(0)
    with pytest.raises(ValueError, match="require observed_at"):
        PopulationCountObservation(
            observation_id="invalid-count",
            flock_id=flock_id,
            status=PopulationObservationStatus.OBSERVED,
            count=10,
            observed_at=None,
            recorded_at=RECORDED,
            source_type="manual_entry",
            method="direct_count",
        )
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_count_observations"
            ).fetchone()[0]
            == 1
        )


def test_count_observation_database_failure_rolls_back(tmp_path, monkeypatch):
    _, flock_id, _, _, _ = _database(tmp_path, monkeypatch)
    with database_connection.get_connection() as connection:
        connection.execute(
            """CREATE TRIGGER fail_count_insert BEFORE INSERT ON
               population_count_observations BEGIN SELECT RAISE(ABORT, 'injected');
               END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        PopulationApplicationService().record_count_observation(_observation(flock_id))
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_count_observations"
            ).fetchone()[0]
            == 0
        )


def test_same_farm_transfer_pair_retry_conflict_and_no_legacy_change(
    tmp_path, monkeypatch
):
    _, source_id, destination_id, daily_id, _ = _database(tmp_path, monkeypatch)
    service = PopulationApplicationService()
    args = {
        "transfer_id": "transfer-1",
        "source_flock_id": source_id,
        "destination_flock_id": destination_id,
        "quantity": 5,
        "effective_at": RECORDED,
        "recorded_at": RECORDED,
        "source_type": "manual_entry",
        "actor_attribution": "self_reported",
        "idempotency_key": "transfer-key",
    }
    assert service.post_same_farm_transfer(**args) == "transfer-1"
    assert (
        service.post_same_farm_transfer(**{**args, "transfer_id": "retry-id"})
        == "transfer-1"
    )
    with pytest.raises(ValueError, match="payload mismatch"):
        service.post_same_farm_transfer(**{**args, "quantity": 6})
    with database_connection.get_connection() as connection:
        legs = connection.execute(
            "SELECT event_kind, flock_id, quantity FROM population_events "
            "WHERE transfer_id = ? ORDER BY event_kind",
            ("transfer-1",),
        ).fetchall()
        assert [(row[0], row[1], row[2]) for row in legs] == [
            ("transfer_in", destination_id, 5),
            ("transfer_out", source_id, 5),
        ]
        assert (
            connection.execute("SELECT COUNT(*) FROM population_transfers").fetchone()[
                0
            ]
            == 1
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM population_events").fetchone()[0]
            == 2
        )
        assert (
            connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?", (daily_id,)
            ).fetchone()[0]
            == 2
        )


def test_transfer_rejects_invalid_and_cross_farm_endpoints(tmp_path, monkeypatch):
    _, source_id, destination_id, _, other_flock_id = _database(
        tmp_path, monkeypatch, second_farm=True
    )
    service = PopulationApplicationService()
    args = {
        "transfer_id": "invalid-transfer",
        "source_flock_id": source_id,
        "destination_flock_id": destination_id,
        "quantity": 1,
        "effective_at": RECORDED,
        "recorded_at": RECORDED,
        "source_type": "manual_entry",
        "actor_attribution": "self_reported",
    }
    with pytest.raises(ValueError, match="positive integer"):
        service.post_same_farm_transfer(**{**args, "quantity": True})
    with pytest.raises(ValueError, match="timezone"):
        service.post_same_farm_transfer(
            **{**args, "effective_at": datetime(2026, 2, 3)}
        )
    with pytest.raises(ValueError, match="Cross-farm"):
        service.post_same_farm_transfer(
            **{**args, "destination_flock_id": other_flock_id}
        )
    with database_connection.get_connection() as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM population_transfers").fetchone()[
                0
            ]
            == 0
        )


def test_transfer_failure_on_second_leg_rolls_back_header_and_first_leg(
    tmp_path, monkeypatch
):
    _, source_id, destination_id, _, _ = _database(tmp_path, monkeypatch)

    original_insert_event = PopulationRepository._insert_event

    def fail_during_inflow(self, event, **kwargs):
        if event.kind is PopulationEventKind.TRANSFER_IN:
            assert (
                self.connection.execute(
                    "SELECT 1 FROM population_transfers WHERE transfer_id = ?",
                    (event.transfer_id,),
                ).fetchone()
                is not None
            )
            assert (
                self.connection.execute(
                    """SELECT 1 FROM population_events
                   WHERE transfer_id = ? AND event_kind = 'transfer_out'""",
                    (event.transfer_id,),
                ).fetchone()
                is not None
            )
            raise RuntimeError("injected inflow operation failure")
        return original_insert_event(self, event, **kwargs)

    monkeypatch.setattr(PopulationRepository, "_insert_event", fail_during_inflow)
    with pytest.raises(RuntimeError, match="injected inflow operation failure"):
        PopulationApplicationService().post_same_farm_transfer(
            transfer_id="will-rollback",
            source_flock_id=source_id,
            destination_flock_id=destination_id,
            quantity=3,
            effective_at=RECORDED,
            recorded_at=RECORDED,
            source_type="manual_entry",
            actor_attribution="self_reported",
            idempotency_key="rollback-transfer",
        )
    with database_connection.get_connection() as connection:
        for table in (
            "population_transfers",
            "population_events",
            "population_transfer_postings",
        ):
            assert (
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
            )


def test_correction_request_capture_is_idempotent_and_not_an_approval(
    tmp_path, monkeypatch
):
    _, source_id, destination_id, _, _ = _database(tmp_path, monkeypatch)
    service = PopulationApplicationService()
    service.post_same_farm_transfer(
        transfer_id="transfer-for-correction",
        source_flock_id=source_id,
        destination_flock_id=destination_id,
        quantity=2,
        effective_at=RECORDED,
        recorded_at=RECORDED,
        source_type="manual_entry",
        actor_attribution="self_reported",
    )
    request = {
        "request_id": "request-1",
        "target_transfer_id": "transfer-for-correction",
        "target_snapshot": "same-farm transfer header",
        "proposed_payload": {"version": 1, "operation": "transfer_cancellation"},
        "correction_reason": "Recorded quantity needs review",
        "requested_at": RECORDED,
        "recorded_at": RECORDED,
        "requester_attribution": "self_reported",
        "idempotency_key": "request-key",
    }
    assert service.request_correction(**request) == "request-1"
    assert (
        service.request_correction(**{**request, "request_id": "retry-request"})
        == "request-1"
    )
    with pytest.raises(ValueError, match="payload mismatch"):
        service.request_correction(**{**request, "correction_reason": "Changed reason"})
    with pytest.raises(ValueError, match="payload mismatch"):
        service.request_correction(
            **{**request, "recorded_at": RECORDED.replace(minute=1)}
        )
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_requests"
            ).fetchone()[0]
            == 1
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_decisions"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_events WHERE transfer_id = ?",
                ("transfer-for-correction",),
            ).fetchone()[0]
            == 2
        )


def test_correction_request_rejects_invalid_target_and_rolls_back_insert(
    tmp_path, monkeypatch
):
    _, source_id, destination_id, _, _ = _database(tmp_path, monkeypatch)
    service = PopulationApplicationService()
    common = {
        "request_id": "request-invalid",
        "target_snapshot": "snapshot",
        "proposed_payload": {"version": 1, "operation": "review"},
        "correction_reason": "Please review",
        "requested_at": RECORDED,
        "recorded_at": RECORDED,
        "requester_attribution": "self_reported",
    }
    with pytest.raises(ValueError, match="exactly one target"):
        service.request_correction(**common)
    service.post_same_farm_transfer(
        transfer_id="transfer-target",
        source_flock_id=source_id,
        destination_flock_id=destination_id,
        quantity=1,
        effective_at=RECORDED,
        recorded_at=RECORDED,
        source_type="manual_entry",
        actor_attribution="self_reported",
    )
    with database_connection.get_connection() as connection:
        connection.execute(
            """CREATE TRIGGER fail_correction_insert BEFORE INSERT ON
               population_correction_requests BEGIN SELECT RAISE(ABORT, 'injected');
               END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="injected"):
        service.request_correction(
            **{**common, "target_transfer_id": "transfer-target"}
        )
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_requests"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_decisions"
            ).fetchone()[0]
            == 0
        )
