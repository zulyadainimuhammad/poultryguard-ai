"""Disposable-database tests for the additive population foundation migration."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import app.database.connection as database_connection
import pytest
from app.database.migrations import runner
from app.database.migrations.versions import add_population_foundation
from app.database.population_policy import POLICY_DEFINITION_HASH, POLICY_VERSION

UTC_START = "2026-01-01T00:00:00.000000Z"
UTC_NEXT_DAY = "2026-01-02T00:00:00.000000Z"
UTC_RECORDED = "2026-01-02T12:00:00.000000Z"
TABLES = {
    "mortality_aggregation_policy_versions",
    "farm_reporting_timezone_history",
    "population_opening_bases",
    "population_opening_basis_sources",
    "daily_mortality_aggregate_revisions",
    "daily_record_mortality_current",
    "population_transfers",
    "population_events",
    "population_transfer_postings",
    "population_count_observations",
    "population_correction_requests",
    "population_correction_decisions",
    "population_projection_write_intents",
    "population_projection_write_intent_current",
}
CANONICAL_TABLES = {
    "mortality_aggregation_policy_versions",
    "daily_mortality_contributions",
    "daily_mortality_contribution_revisions",
    "daily_mortality_contribution_current",
    "daily_mortality_aggregate_revisions",
    "daily_mortality_aggregate_memberships",
    "daily_record_mortality_current",
    "ledger_daily_record_keys",
    "population_correction_effects",
    "population_correction_completion_markers",
    "population_projection_write_intent_current",
}


def _initialised_database(tmp_path: Path, monkeypatch) -> Path:
    database_path = tmp_path / "population-migration.sqlite3"
    monkeypatch.setattr(database_connection, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database_connection, "DATABASE_PATH", database_path)
    database_connection.initialise_database()
    return database_path


def _connect() -> sqlite3.Connection:
    return database_connection.get_connection()


def test_append_only_identity_rules_are_valid_and_generate_guards():
    mutable_tables = {
        "daily_record_mortality_current",
        "daily_mortality_contribution_current",
        "population_projection_write_intents",
    }
    for table_name, rules in add_population_foundation.APPEND_ONLY_IDENTITIES:
        assert isinstance(rules, tuple)
        generated = add_population_foundation._append_only_triggers(
            table_name, rules, mutable=table_name in mutable_tables
        )
        assert any(f"trg_{table_name}_no_replace" in sql for sql in generated)
        assert any(f"trg_{table_name}_no_delete" in sql for sql in generated)
        assert any(f"trg_{table_name}_no_update" in sql for sql in generated) == (
            table_name not in mutable_tables
        )
        for columns, condition in rules:
            assert isinstance(columns, tuple) and columns
            assert all(isinstance(column, str) and column for column in columns)
            assert condition is None or isinstance(condition, str)

    revision_trigger = next(
        sql
        for sql in add_population_foundation.APPEND_ONLY_TRIGGER_SQL
        if "trg_daily_mortality_aggregate_revisions_no_replace" in sql
    )
    assert "NEW.previous_revision_id IS NULL" in revision_trigger
    event_trigger = next(
        sql
        for sql in add_population_foundation.APPEND_ONLY_TRIGGER_SQL
        if "trg_population_events_no_replace" in sql
    )
    assert "NEW.event_kind = 'mortality'" in event_trigger
    assert "NEW.event_kind IN ('transfer_out', 'transfer_in')" in event_trigger

    with pytest.raises(ValueError, match="Invalid append-only identity rule"):
        add_population_foundation._append_only_triggers("example", (("id",), None))


def _insert_farm_and_flock(
    connection: sqlite3.Connection,
    *,
    farm_name: str = "Farm",
    flock_name: str = "Flock",
    mortality: int = 0,
    record_date: str = "2026-01-02",
) -> tuple[int, int, int]:
    farm_id = connection.execute(
        "INSERT INTO farms (farm_name, farmer_name) VALUES (?, 'Operator')",
        (farm_name,),
    ).lastrowid
    flock_id = connection.execute(
        """
        INSERT INTO flocks (farm_id, flock_name, species, initial_count)
        VALUES (?, ?, 'Chicken', 100)
        """,
        (farm_id, flock_name),
    ).lastrowid
    daily_record_id = connection.execute(
        """
        INSERT INTO daily_records (flock_id, record_date, mortality)
        VALUES (?, ?, ?)
        """,
        (flock_id, record_date, mortality),
    ).lastrowid
    return farm_id, flock_id, daily_record_id


def _insert_timezone(
    connection: sqlite3.Connection,
    farm_id: int,
    setting_id: str = "timezone-1",
    *,
    timezone_name: str = "UTC",
    effective_from: str = UTC_START,
) -> None:
    connection.execute(
        """
        INSERT INTO farm_reporting_timezone_history (
            timezone_setting_id, farm_id, timezone_name, effective_from_utc,
            recorded_at_utc, source_type, actor_attribution
        )
        VALUES (?, ?, ?, ?, ?, 'manual_entry', 'self_reported')
        """,
        (setting_id, farm_id, timezone_name, effective_from, UTC_RECORDED),
    )


def _insert_opening(
    connection: sqlite3.Connection,
    flock_id: int,
    *,
    opening_id: str = "opening-1",
    timezone_setting_id: str = "timezone-1",
    population: int = 0,
    basis_type: str = "new_flock_zero",
) -> None:
    approval = None if basis_type == "new_flock_zero" else "approval-ref"
    evidence = None if basis_type == "new_flock_zero" else "evidence-ref"
    connection.execute(
        """
        INSERT INTO population_opening_bases (
            opening_id, flock_id, timezone_setting_id, opening_population,
            basis_type, effective_at, recorded_at, source_type,
            calculation_version, evidence_reference, known_limitations,
            product_owner_approval_reference, actor_attribution
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'manual_entry', NULL, ?, '',
                ?, 'self_reported')
        """,
        (
            opening_id,
            flock_id,
            timezone_setting_id,
            population,
            basis_type,
            UTC_START,
            UTC_RECORDED,
            evidence,
            approval,
        ),
    )


def _insert_revision(
    connection: sqlite3.Connection,
    *,
    revision_id: str,
    daily_record_id: int,
    record_date: str = "2026-01-02",
    revision_number: int = 1,
    mortality: int | None = 2,
    status: str = "reported",
    previous_revision_id: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
    timezone: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO daily_mortality_aggregate_revisions (
            revision_id, daily_record_id, revision_number, record_date, status,
            reported_mortality, recorded_at, source_type, actor_attribution,
            previous_revision_id, reporting_timezone, reporting_period_start,
            reporting_period_end, aggregation_policy_version,
            aggregation_policy_hash, membership_manifest_hash
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'manual_entry', 'self_reported',
                ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            revision_id,
            daily_record_id,
            revision_number,
            record_date,
            status,
            mortality,
            UTC_RECORDED,
            previous_revision_id,
            timezone,
            period_start,
            period_end,
            POLICY_VERSION,
            POLICY_DEFINITION_HASH,
            "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945",
        ),
    )


def _insert_event(
    connection: sqlite3.Connection,
    *,
    event_id: str,
    flock_id: int,
    quantity: int = 5,
    event_kind: str = "initial_placement",
    effective_at: str = "2026-01-01T00:00:00.000001Z",
    transfer_id: str | None = None,
    counterparty_flock_id: int | None = None,
    daily_record_id: int | None = None,
    revision_id: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
    reporting_date: str | None = None,
    timezone: str | None = None,
    correction_decision_id: str | None = None,
    reversal_of_event_id: str | None = None,
    adjustment_direction: str | None = None,
    reason: str | None = None,
    ledger_origin: str = "legacy_0003",
    canonical_contribution_revision_id: str | None = None,
    canonical_aggregate_revision_id: str | None = None,
) -> None:
    precision = "reporting_period" if period_start is not None else "exact_instant"
    connection.execute(
        """
        INSERT INTO population_events (
            event_id, flock_id, event_kind, quantity, reporting_precision,
            effective_at, effective_period_start, effective_period_end,
            reporting_date, reporting_timezone, recorded_at, source_type,
            actor_attribution, adjustment_direction, reason, daily_record_id,
            mortality_revision_id, transfer_id, counterparty_flock_id,
            correction_decision_id, reversal_of_event_id, ledger_origin,
            canonical_contribution_revision_id, canonical_aggregate_revision_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual_entry',
                'self_reported', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            flock_id,
            event_kind,
            quantity,
            precision,
            effective_at if precision == "exact_instant" else None,
            period_start,
            period_end,
            reporting_date,
            timezone,
            UTC_RECORDED,
            adjustment_direction,
            reason,
            daily_record_id,
            revision_id,
            transfer_id,
            counterparty_flock_id,
            correction_decision_id,
            reversal_of_event_id,
            ledger_origin,
            canonical_contribution_revision_id,
            canonical_aggregate_revision_id,
        ),
    )


def _insert_transfer(
    connection: sqlite3.Connection,
    transfer_id: str,
    source_flock_id: int,
    destination_flock_id: int,
    *,
    quantity: int = 3,
    effective_at: str = "2026-01-01T00:00:00.000001Z",
    correction_decision_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO population_transfers (
            transfer_id, source_flock_id, destination_flock_id, quantity,
            effective_at, recorded_at, source_type, idempotency_scope,
            idempotency_key, payload_hash, correction_decision_id
        )
        VALUES (?, ?, ?, ?, ?, ?, 'manual_entry', 'test', ?, ?, ?)
        """,
        (
            transfer_id,
            source_flock_id,
            destination_flock_id,
            quantity,
            effective_at,
            UTC_RECORDED,
            f"key-{transfer_id}",
            "a" * 64,
            correction_decision_id,
        ),
    )


def _insert_transfer_leg(
    connection: sqlite3.Connection,
    *,
    event_id: str,
    transfer_id: str,
    kind: str,
    flock_id: int,
    counterparty_flock_id: int,
    quantity: int = 3,
    effective_at: str = "2026-01-01T00:00:00.000001Z",
    correction_decision_id: str | None = None,
) -> None:
    _insert_event(
        connection,
        event_id=event_id,
        flock_id=flock_id,
        quantity=quantity,
        event_kind=kind,
        effective_at=effective_at,
        transfer_id=transfer_id,
        counterparty_flock_id=counterparty_flock_id,
        correction_decision_id=correction_decision_id,
    )


def _insert_population_correction_request(
    connection: sqlite3.Connection,
    *,
    request_id: str,
    payload: str,
    target_event_id: str | None = None,
    target_transfer_id: str | None = None,
    target_mortality_revision_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO population_correction_requests (
            request_id, target_population_event_id, target_transfer_id,
            target_mortality_revision_id, target_snapshot, proposed_payload,
            payload_format_version, correction_reason, requester_attribution,
            requested_at, recorded_at
        ) VALUES (?, ?, ?, ?, 'immutable original snapshot', ?, 1,
                  'Correct a recorded fact', 'self_reported', ?, ?)
        """,
        (
            request_id,
            target_event_id,
            target_transfer_id,
            target_mortality_revision_id,
            payload,
            UTC_RECORDED,
            UTC_RECORDED,
        ),
    )


def _approve_population_correction(
    connection: sqlite3.Connection,
    *,
    request_id: str,
    decision_id: str,
    old_mortality_revision_id: str | None = None,
    new_mortality_revision_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO population_correction_decisions (
            decision_id, request_id, outcome, decision_reason,
            decider_attribution, decision_at, recorded_at,
            old_mortality_revision_id, new_mortality_revision_id
        ) VALUES (?, ?, 'approved', 'Approved exact correction',
                  'self_reported', ?, ?, ?, ?)
        """,
        (
            decision_id,
            request_id,
            UTC_RECORDED,
            UTC_RECORDED,
            old_mortality_revision_id,
            new_mortality_revision_id,
        ),
    )


def _insert_correction_effect(
    connection: sqlite3.Connection,
    *,
    effect_id: str,
    decision_id: str,
    request_id: str,
    effect_kind: str,
    target_event_id: str | None = None,
    target_revision_id: str | None = None,
    target_transfer_id: str | None = None,
    result_event_id: str | None = None,
    result_revision_id: str | None = None,
    result_transfer_id: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO population_correction_effects (
            effect_id, decision_id, request_id, effect_kind, target_event_id,
            target_revision_id, target_transfer_id, result_event_id,
            result_revision_id, result_transfer_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            effect_id,
            decision_id,
            request_id,
            effect_kind,
            target_event_id,
            target_revision_id,
            target_transfer_id,
            result_event_id,
            result_revision_id,
            result_transfer_id,
        ),
    )


def _complete_population_correction(
    connection: sqlite3.Connection,
    *,
    decision_id: str,
    completion_kind: str,
    effect_count: int,
) -> None:
    approved = connection.execute(
        """SELECT request.request_id, request.proposed_payload
           FROM population_correction_decisions AS decision
           JOIN population_correction_requests AS request
             ON request.request_id = decision.request_id
           WHERE decision.decision_id = ?""",
        (decision_id,),
    ).fetchone()
    direct_command = json.dumps(
        {
            "request_id": approved["request_id"],
            "approved_payload": approved["proposed_payload"],
            "decision_id": decision_id,
            "completion_kind": completion_kind,
            "effect_count": effect_count,
            "completed_at": UTC_RECORDED,
            "actor_attribution": "self_reported",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    # Direct SQL tests provide an explicit command hash. SQLite independently
    # validates the approved effect set; this is not that validation proof.
    completion_hash = hashlib.sha256(direct_command.encode("utf-8")).hexdigest()
    connection.execute(
        """
        INSERT INTO population_correction_completion_markers (
            decision_id, completed_at, completion_kind, effect_count,
            completion_payload_hash, actor_attribution
        ) VALUES (?, ?, ?, ?, ?, 'self_reported')
        """,
        (
            decision_id,
            UTC_RECORDED,
            completion_kind,
            effect_count,
            completion_hash,
        ),
    )


def _population_table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        if row[0] in TABLES
    }


def test_fresh_migration_registers_all_population_tables_once(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)

    with _connect() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert runner.migrate(connection) == ["0001", "0002", "0003"]
        assert _population_table_names(connection) == TABLES
        assert add_population_foundation.validate(connection) is None

        ledger_row = connection.execute(
            """
            SELECT name, checksum FROM schema_migrations WHERE version = '0003'
            """
        ).fetchone()
        assert tuple(ledger_row) == (
            add_population_foundation.NAME,
            add_population_foundation.CHECKSUM,
        )
        assert runner.migrate(connection) == []
        assert runner.migration_status(connection)["pending_versions"] == []
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            connection.execute(
                """
                INSERT INTO farm_reporting_timezone_history (
                    timezone_setting_id, farm_id, timezone_name, effective_from_utc,
                    recorded_at_utc, source_type, actor_attribution
                )
                VALUES (
                    'orphan-timezone', 999, 'UTC', ?, ?, 'manual_entry',
                    'self_reported'
                )
                """,
                (UTC_START, UTC_RECORDED),
            )

        mortality = next(
            row
            for row in connection.execute("PRAGMA table_info('daily_records')")
            if row["name"] == "mortality"
        )
        assert mortality["notnull"] == 1
        assert mortality["dflt_value"] == "0"


def test_fresh_migration_creates_canonical_entities_without_synthetic_history(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)

    with _connect() as connection:
        assert runner.migrate(connection) == ["0001", "0002", "0003"]
        canonical_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
            if row[0] in CANONICAL_TABLES
        }
        assert canonical_tables == CANONICAL_TABLES
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM daily_mortality_contributions"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM daily_mortality_aggregate_memberships"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM population_events").fetchone()[0]
            == 0
        )


def test_populated_migration_preserves_legacy_and_measurement_history(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        farm_id, flock_id, first_record_id = _insert_farm_and_flock(
            connection, mortality=0
        )
        duplicate_record_id = connection.execute(
            """
            INSERT INTO daily_records (flock_id, record_date, mortality, notes)
            VALUES (?, '2026-01-02', 5, 'historical duplicate')
            """,
            (flock_id,),
        ).lastrowid
        third_record_id = connection.execute(
            """
            INSERT INTO daily_records (flock_id, record_date, mortality, notes)
            VALUES (?, '2026-01-03', 7, 'preserved')
            """,
            (flock_id,),
        ).lastrowid

    registered_migrations = runner.MIGRATIONS
    monkeypatch.setattr(runner, "MIGRATIONS", registered_migrations[:2])
    with _connect() as connection:
        assert runner.migrate(connection) == ["0001", "0002"]
        connection.execute(
            """
            INSERT INTO measurement_observations (
                observation_id, flock_id, daily_record_id, record_date,
                metric_name, value_numeric, unit, recorded_at, source_type,
                quality_status
            )
            VALUES (
                'legacy-observation', ?, ?, '2026-01-02', 'feed_kg', 1.5, 'kg',
                '2026-01-02T12:00:00Z', 'manual_entry', 'observed'
            )
            """,
            (flock_id, first_record_id),
        )
        connection.execute(
            """
            INSERT INTO measurement_correction_requests (
                request_id, target_observation_id, proposed_value_numeric,
                correction_reason, requested_at
            )
            VALUES (
                'legacy-request', 'legacy-observation', 2.5,
                'Preserve correction history', '2026-01-03T12:00:00Z'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO measurement_observations (
                observation_id, flock_id, daily_record_id, record_date,
                metric_name, value_numeric, unit, recorded_at, source_type,
                quality_status, supersedes_observation_id, correction_reason
            )
            VALUES (
                'legacy-successor', ?, ?, '2026-01-02', 'feed_kg', 2.5, 'kg',
                '2026-01-03T12:30:00Z', 'manual_entry', 'observed',
                'legacy-observation', 'Preserve correction history'
            )
            """,
            (flock_id, first_record_id),
        )
        connection.execute(
            """
            INSERT INTO measurement_correction_request_events (
                event_id, request_id, outcome, outcome_reason, event_at,
                created_observation_id
            )
            VALUES (
                'legacy-decision', 'legacy-request', 'approved', 'Reviewed',
                '2026-01-03T13:00:00Z', 'legacy-successor'
            )
            """
        )
        connection.execute(
            """
            INSERT INTO measurement_observations (
                observation_id, flock_id, daily_record_id, record_date,
                metric_name, value_numeric, unit, recorded_at, source_type,
                quality_status
            )
            VALUES (
                'legacy-review-candidate', ?, ?, '2026-01-02', 'feed_kg', 3.5,
                'kg', '2026-01-04T12:00:00Z', 'manual_entry',
                'pending_validation'
            )
            """,
            (flock_id, first_record_id),
        )
        connection.execute(
            """
            INSERT INTO measurement_quality_review_events (
                event_id, observation_id, decision, review_reason, reviewed_at
            )
            VALUES (
                'legacy-quality-review', 'legacy-review-candidate', 'accepted',
                'Preserve review history', '2026-01-04T13:00:00Z'
            )
            """
        )

    monkeypatch.setattr(runner, "MIGRATIONS", registered_migrations)
    with _connect() as connection:
        before_rows = {
            table: [
                tuple(row)
                for row in connection.execute(
                    f'SELECT * FROM "{table}" ORDER BY 1'
                ).fetchall()
            ]
            for table in (
                "farms",
                "flocks",
                "daily_records",
                "measurement_observations",
                "measurement_correction_requests",
                "measurement_correction_request_events",
                "measurement_quality_review_events",
            )
        }
        before_schema = {
            (row["type"], row["name"]): row["sql"]
            for row in connection.execute(
                """
                SELECT type, name, tbl_name, sql FROM sqlite_master
                WHERE type = 'table'
                  AND tbl_name IN ('farms', 'flocks', 'daily_records')
                ORDER BY type, name
                """
            )
        }
        assert runner.migrate(connection) == ["0003"]
        after_rows = {
            table: [
                tuple(row)
                for row in connection.execute(
                    f'SELECT * FROM "{table}" ORDER BY 1'
                ).fetchall()
            ]
            for table in before_rows
        }
        after_schema = {
            (row["type"], row["name"]): row["sql"]
            for row in connection.execute(
                """
                SELECT type, name, tbl_name, sql FROM sqlite_master
                WHERE type = 'table'
                  AND tbl_name IN ('farms', 'flocks', 'daily_records')
                ORDER BY type, name
                """
            )
        }

        assert after_rows == before_rows
        assert after_schema == before_schema
        assert tuple(row[0] for row in before_rows["daily_records"]) == (
            first_record_id,
            duplicate_record_id,
            third_record_id,
        )
        assert [row[5] for row in before_rows["daily_records"]] == [0, 5, 7]
        assert (
            connection.execute("SELECT COUNT(*) FROM population_events").fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM daily_mortality_aggregate_revisions"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_opening_bases"
            ).fetchone()[0]
            == 0
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert farm_id > 0


@pytest.mark.parametrize("recursive_triggers", [0, 1])
def test_population_constraints_revision_gate_and_replace_guards(
    tmp_path: Path, monkeypatch, recursive_triggers: int
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        connection.execute(f"PRAGMA recursive_triggers = {recursive_triggers}")
        assert connection.execute("PRAGMA recursive_triggers").fetchone()[0] == (
            recursive_triggers
        )
        farm_id, flock_id, daily_record_id = _insert_farm_and_flock(
            connection, mortality=2
        )
        _insert_timezone(connection, farm_id)
        _insert_opening(connection, flock_id)
        connection.execute(
            """
            INSERT INTO population_opening_basis_sources (
                opening_id, source_kind, source_record_id_type, source_record_id
            )
            VALUES ('opening-1', 'daily_record', 'integer', ?)
            """,
            (str(daily_record_id),),
        )
        period_start = "2026-01-02T00:00:00.000000Z"
        period_end = "2026-01-03T00:00:00.000000Z"
        _insert_revision(
            connection,
            revision_id="revision-1",
            daily_record_id=daily_record_id,
            period_start=period_start,
            period_end=period_end,
            timezone="UTC",
        )
        connection.execute(
            """
            INSERT INTO daily_record_mortality_current (daily_record_id, revision_id)
            VALUES (?, 'revision-1')
            """,
            (daily_record_id,),
        )
        _insert_event(
            connection,
            event_id="placement-1",
            flock_id=flock_id,
        )
        _insert_event(
            connection,
            event_id="mortality-1",
            flock_id=flock_id,
            quantity=2,
            event_kind="mortality",
            daily_record_id=daily_record_id,
            revision_id="revision-1",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
        )

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                """
                INSERT OR REPLACE INTO population_events (
                    event_id, flock_id, event_kind, quantity,
                    reporting_precision, effective_at, recorded_at, source_type
                )
                VALUES (
                    'placement-1', ?, 'initial_placement', 9, 'exact_instant',
                    '2026-01-01T00:00:00.000001Z',
                    '2026-01-02T12:00:00.000000Z', 'manual_entry'
                )
                """,
                (flock_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                """
                INSERT OR REPLACE INTO population_events (
                    event_id, flock_id, event_kind, quantity, reporting_precision,
                    effective_period_start, effective_period_end, reporting_date,
                    reporting_timezone, recorded_at, source_type, daily_record_id,
                    mortality_revision_id
                )
                VALUES (
                    'mortality-replacement', ?, 'mortality', 2, 'reporting_period',
                    ?, ?, '2026-01-02', 'UTC',
                    '2026-01-02T12:00:00.000000Z', 'manual_entry', ?, 'revision-1'
                )
                """,
                (flock_id, period_start, period_end, daily_record_id),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE population_events SET quantity = 4 "
                "WHERE event_id = 'placement-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM population_events WHERE event_id = 'placement-1'"
            )

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                """
                INSERT OR REPLACE INTO farm_reporting_timezone_history (
                    timezone_setting_id, farm_id, timezone_name,
                    effective_from_utc, recorded_at_utc, source_type,
                    actor_attribution
                )
                VALUES (
                    'timezone-replacement', ?, 'America/Los_Angeles', ?,
                    '2026-01-02T12:00:00.000000Z', 'manual_entry',
                    'self_reported'
                )
                """,
                (farm_id, UTC_START),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT OR REPLACE INTO daily_mortality_aggregate_revisions (
                    revision_id, daily_record_id, revision_number, record_date,
                    status, reported_mortality, recorded_at, source_type,
                    actor_attribution
                )
                VALUES (
                    'alternate-root', ?, 1, '2026-01-02', 'reported', 2,
                    '2026-01-02T12:00:00.000000Z', 'manual_entry',
                    'self_reported'
                )
                """,
                (daily_record_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE daily_mortality_aggregate_revisions "
                "SET reported_mortality = 0 WHERE revision_id = 'revision-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM daily_mortality_aggregate_revisions "
                "WHERE revision_id = 'revision-1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="gated|disabled"):
            _insert_revision(
                connection,
                revision_id="missing-revision",
                daily_record_id=daily_record_id,
                revision_number=2,
                mortality=None,
                status="missing",
                previous_revision_id="revision-1",
            )
        with pytest.raises(sqlite3.IntegrityError, match="daily-record chain"):
            _insert_revision(
                connection,
                revision_id="wrong-date",
                daily_record_id=daily_record_id,
                record_date="2026-01-03",
                revision_number=2,
                mortality=3,
                previous_revision_id="revision-1",
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO population_count_observations (
                    observation_id, flock_id, status, count, recorded_at,
                    source_type, method, coverage_limitations
                )
                VALUES ('bad-zero', ?, 'observed', NULL, ?, 'manual_entry',
                        'direct', '')
                """,
                (flock_id, UTC_RECORDED),
            )
        connection.execute(
            """
            INSERT INTO population_count_observations (
                observation_id, flock_id, status, count, observed_at,
                recorded_at, source_type, method, coverage_limitations
            )
            VALUES (
                'observed-zero', ?, 'observed', 0,
                '2026-01-02T11:00:00.000000Z', ?, 'manual_entry', 'direct', ''
            )
            """,
            (flock_id, UTC_RECORDED),
        )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                """
                INSERT OR REPLACE INTO population_count_observations (
                    observation_id, flock_id, status, count, observed_at,
                    recorded_at, source_type, method, coverage_limitations
                )
                VALUES (
                    'observed-zero', ?, 'observed', 8,
                    '2026-01-02T11:00:00.000000Z', ?, 'manual_entry', 'direct', ''
                )
                """,
                (flock_id, UTC_RECORDED),
            )


def test_transfer_posting_requires_matching_paired_same_farm_legs(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        farm_id, source_flock, _ = _insert_farm_and_flock(
            connection, flock_name="Source"
        )
        destination_flock = connection.execute(
            """
            INSERT INTO flocks (farm_id, flock_name, species, initial_count)
            VALUES (?, 'Destination', 'Chicken', 50)
            """,
            (farm_id,),
        ).lastrowid
        _insert_timezone(connection, farm_id)
        _insert_opening(connection, source_flock, opening_id="opening-source")
        _insert_opening(
            connection,
            destination_flock,
            opening_id="opening-destination",
        )
        _insert_transfer(connection, "transfer-1", source_flock, destination_flock)
        _insert_transfer_leg(
            connection,
            event_id="transfer-out-1",
            transfer_id="transfer-1",
            kind="transfer_out",
            flock_id=source_flock,
            counterparty_flock_id=destination_flock,
        )
        with pytest.raises(sqlite3.IntegrityError, match="two matching"):
            connection.execute(
                """
                INSERT INTO population_transfer_postings (
                    transfer_id, posted_at, actor_attribution
                )
                VALUES ('transfer-1', ?, 'self_reported')
                """,
                (UTC_RECORDED,),
            )

        _insert_transfer_leg(
            connection,
            event_id="transfer-in-1",
            transfer_id="transfer-1",
            kind="transfer_in",
            flock_id=destination_flock,
            counterparty_flock_id=source_flock,
        )
        connection.execute(
            """
            INSERT INTO population_transfer_postings (
                transfer_id, posted_at, actor_attribution
            )
            VALUES ('transfer-1', ?, 'self_reported')
            """,
            (UTC_RECORDED,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                """
                INSERT OR REPLACE INTO population_transfer_postings (
                    transfer_id, posted_at, actor_attribution
                )
                VALUES ('transfer-1', ?, 'self_reported')
                """,
                ("2026-01-03T12:00:00.000000Z",),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM population_transfer_postings "
                "WHERE transfer_id = 'transfer-1'"
            )

        with pytest.raises(sqlite3.IntegrityError):
            _insert_transfer_leg(
                connection,
                event_id="duplicate-out",
                transfer_id="transfer-1",
                kind="transfer_out",
                flock_id=source_flock,
                counterparty_flock_id=destination_flock,
            )

        other_farm, other_flock, _ = _insert_farm_and_flock(
            connection, farm_name="Other farm", flock_name="Other flock"
        )
        _insert_timezone(connection, other_farm, setting_id="timezone-other-farm")
        _insert_opening(
            connection,
            other_flock,
            opening_id="opening-other-farm",
            timezone_setting_id="timezone-other-farm",
        )
        _insert_transfer(connection, "cross-farm-transfer", source_flock, other_flock)
        _insert_transfer_leg(
            connection,
            event_id="cross-farm-out",
            transfer_id="cross-farm-transfer",
            kind="transfer_out",
            flock_id=source_flock,
            counterparty_flock_id=other_flock,
        )
        _insert_transfer_leg(
            connection,
            event_id="cross-farm-in",
            transfer_id="cross-farm-transfer",
            kind="transfer_in",
            flock_id=other_flock,
            counterparty_flock_id=source_flock,
        )
        with pytest.raises(sqlite3.IntegrityError, match="same-farm"):
            connection.execute(
                """
                INSERT INTO population_transfer_postings (
                    transfer_id, posted_at, actor_attribution
                )
                VALUES ('cross-farm-transfer', ?, 'self_reported')
                """,
                (UTC_RECORDED,),
            )
        assert (
            connection.execute(
                """
            SELECT COUNT(*) FROM population_transfer_postings
            WHERE transfer_id = 'cross-farm-transfer'
            """
            ).fetchone()[0]
            == 0
        )


def test_correction_revision_and_event_lineage_is_constrained(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        farm_id, flock_id, daily_record_id = _insert_farm_and_flock(
            connection, mortality=2
        )
        _insert_timezone(connection, farm_id)
        _insert_opening(connection, flock_id)
        period_start = "2026-01-02T00:00:00.000000Z"
        period_end = "2026-01-03T00:00:00.000000Z"
        _insert_revision(
            connection,
            revision_id="revision-1",
            daily_record_id=daily_record_id,
            period_start=period_start,
            period_end=period_end,
            timezone="UTC",
        )
        connection.execute(
            """
            INSERT INTO daily_record_mortality_current (daily_record_id, revision_id)
            VALUES (?, 'revision-1')
            """,
            (daily_record_id,),
        )
        _insert_event(
            connection,
            event_id="mortality-1",
            flock_id=flock_id,
            quantity=2,
            event_kind="mortality",
            daily_record_id=daily_record_id,
            revision_id="revision-1",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
        )
        connection.execute(
            """
            INSERT INTO population_correction_requests (
                request_id, target_mortality_revision_id, target_snapshot,
                proposed_payload, payload_format_version, correction_reason,
                requester_attribution, requested_at, recorded_at
            )
            VALUES (
                'request-1', 'revision-1', 'reported mortality = 2',
                '{"reported_mortality":3}', 1, 'Corrected count',
                'self_reported', ?, ?
            )
            """,
            (UTC_RECORDED, UTC_RECORDED),
        )
        _insert_revision(
            connection,
            revision_id="revision-2",
            daily_record_id=daily_record_id,
            revision_number=2,
            mortality=3,
            previous_revision_id="revision-1",
            period_start=period_start,
            period_end=period_end,
            timezone="UTC",
        )
        connection.execute(
            "UPDATE daily_records SET mortality = 3 WHERE id = ?",
            (daily_record_id,),
        )
        connection.execute(
            """
            INSERT INTO population_correction_decisions (
                decision_id, request_id, outcome, decision_reason,
                decider_attribution, decision_at, recorded_at,
                old_mortality_revision_id, new_mortality_revision_id
            )
            VALUES (
                'decision-1', 'request-1', 'approved', 'Reviewed',
                'self_reported', ?, ?, 'revision-1', 'revision-2'
            )
            """,
            (UTC_RECORDED, UTC_RECORDED),
        )
        connection.execute(
            """
            UPDATE daily_record_mortality_current
            SET revision_id = 'revision-2'
            WHERE daily_record_id = ?
            """,
            (daily_record_id,),
        )
        _insert_event(
            connection,
            event_id="reversal-1",
            flock_id=flock_id,
            quantity=2,
            event_kind="reversal",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
            correction_decision_id="decision-1",
            reversal_of_event_id="mortality-1",
            reason="Corrected count",
        )
        _insert_event(
            connection,
            event_id="mortality-2",
            flock_id=flock_id,
            quantity=3,
            event_kind="mortality",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
            daily_record_id=daily_record_id,
            revision_id="revision-2",
            correction_decision_id="decision-1",
        )
        assert (
            connection.execute(
                """
            SELECT mortality FROM daily_records WHERE id = ?
            """,
                (daily_record_id,),
            ).fetchone()[0]
            == 3
        )
        assert (
            connection.execute(
                """
            SELECT revision_id FROM daily_record_mortality_current
            WHERE daily_record_id = ?
            """,
                (daily_record_id,),
            ).fetchone()[0]
            == "revision-2"
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO population_correction_decisions (
                    decision_id, request_id, outcome, decision_reason,
                    decider_attribution, decision_at, recorded_at
                )
                VALUES (
                    'decision-duplicate', 'request-1', 'rejected', 'Duplicate',
                    'self_reported', ?, ?
                )
                """,
                (UTC_RECORDED, UTC_RECORDED),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                """
                INSERT OR REPLACE INTO population_correction_decisions (
                    decision_id, request_id, outcome, decision_reason,
                    decider_attribution, decision_at, recorded_at,
                    old_mortality_revision_id, new_mortality_revision_id
                )
                VALUES (
                    'decision-replacement', 'request-1', 'approved', 'Replace',
                    'self_reported', ?, ?, 'revision-1', 'revision-2'
                )
                """,
                (UTC_RECORDED, UTC_RECORDED),
            )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_event(
                connection,
                event_id="reversal-of-reversal",
                flock_id=flock_id,
                quantity=2,
                event_kind="reversal",
                period_start=period_start,
                period_end=period_end,
                reporting_date="2026-01-02",
                timezone="UTC",
                correction_decision_id="decision-1",
                reversal_of_event_id="reversal-1",
                reason="Not permitted",
            )


def _event_correction_fixture(
    connection: sqlite3.Connection,
    *,
    payload: str | None = None,
) -> tuple[int, str, str]:
    farm_id, flock_id, _ = _insert_farm_and_flock(connection)
    _insert_timezone(connection, farm_id)
    _insert_opening(connection, flock_id)
    _insert_event(
        connection,
        event_id="event-original",
        flock_id=flock_id,
        event_kind="sale",
        quantity=4,
    )
    if payload is None:
        payload = _event_correction_payload(flock_id, quantity=7)
    _insert_population_correction_request(
        connection,
        request_id="event-request",
        target_event_id="event-original",
        payload=payload,
    )
    _approve_population_correction(
        connection,
        request_id="event-request",
        decision_id="event-decision",
    )
    _insert_event(
        connection,
        event_id="event-reversal",
        flock_id=flock_id,
        event_kind="reversal",
        quantity=4,
        correction_decision_id="event-decision",
        reversal_of_event_id="event-original",
        reason="Corrected sale",
    )
    return flock_id, "event-request", "event-decision"


def _event_correction_payload(
    flock_id: int, *, quantity: int, target_event_id: str = "event-original"
) -> str:
    return json.dumps(
        {
            "version": 1,
            "operation": "event_correction",
            "target_event_id": target_event_id,
            "reversal_event_id": "event-reversal",
            "replacement_event_id": "event-replacement",
            "replacement": {
                "event_kind": "sale",
                "flock_id": flock_id,
                "quantity": quantity,
                "reporting_precision": "exact_instant",
                "effective_at": "2026-01-01T00:00:00.000001Z",
                "effective_period_start": None,
                "effective_period_end": None,
                "reporting_date": None,
                "reporting_timezone": None,
                "adjustment_direction": None,
                "reason": "Corrected sale",
            },
        },
        separators=(",", ":"),
    )


def _insert_event_correction_replacement(
    connection: sqlite3.Connection,
    *,
    flock_id: int,
    event_id: str = "event-replacement",
    quantity: int = 7,
) -> None:
    _insert_event(
        connection,
        event_id=event_id,
        flock_id=flock_id,
        event_kind="sale",
        quantity=quantity,
        correction_decision_id="event-decision",
        reason="Corrected sale",
    )


def _insert_event_correction_effects(
    connection: sqlite3.Connection,
    *,
    request_id: str = "event-request",
    reversal_target: str = "event-original",
    replacement_target: str = "event-original",
    replacement_event: str = "event-replacement",
) -> None:
    _insert_correction_effect(
        connection,
        effect_id="effect-reversal",
        decision_id="event-decision",
        request_id=request_id,
        effect_kind="event_reversal",
        target_event_id=reversal_target,
        result_event_id="event-reversal",
    )
    _insert_correction_effect(
        connection,
        effect_id="effect-replacement",
        decision_id="event-decision",
        request_id=request_id,
        effect_kind="event_replacement",
        target_event_id=replacement_target,
        result_event_id=replacement_event,
    )


def _transfer_correction_payload(
    *,
    operation: str,
    source_flock_id: int | None = None,
    destination_flock_id: int | None = None,
    quantity: int | None = None,
) -> str:
    payload = {
        "version": 1,
        "operation": operation,
        "target_transfer_id": "transfer-original",
        "target_out_event_id": "transfer-original-out",
        "target_in_event_id": "transfer-original-in",
        "reversal_out_event_id": "transfer-reversal-out",
        "reversal_in_event_id": "transfer-reversal-in",
    }
    if operation == "transfer_replacement":
        payload.update(
            {
                "replacement_transfer_id": "transfer-replacement",
                "replacement_out_event_id": "transfer-replacement-out",
                "replacement_in_event_id": "transfer-replacement-in",
                "replacement": {
                    "source_flock_id": source_flock_id,
                    "destination_flock_id": destination_flock_id,
                    "quantity": quantity,
                    "effective_at": "2026-01-01T00:00:00.000001Z",
                },
            }
        )
    return json.dumps(payload, separators=(",", ":"))


def _transfer_correction_fixture(
    connection: sqlite3.Connection,
    *,
    operation: str = "transfer_cancellation",
    replacement_quantity: int = 2,
) -> tuple[int, int]:
    farm_id, source_flock_id, _ = _insert_farm_and_flock(
        connection, flock_name="Transfer source"
    )
    destination_flock_id = connection.execute(
        """
        INSERT INTO flocks (farm_id, flock_name, species, initial_count)
        VALUES (?, 'Transfer destination', 'Chicken', 50)
        """,
        (farm_id,),
    ).lastrowid
    _insert_timezone(connection, farm_id)
    _insert_opening(connection, source_flock_id, opening_id="opening-transfer-source")
    _insert_opening(
        connection,
        destination_flock_id,
        opening_id="opening-transfer-destination",
    )
    _insert_transfer(
        connection,
        "transfer-original",
        source_flock_id,
        destination_flock_id,
    )
    _insert_transfer_leg(
        connection,
        event_id="transfer-original-out",
        transfer_id="transfer-original",
        kind="transfer_out",
        flock_id=source_flock_id,
        counterparty_flock_id=destination_flock_id,
    )
    _insert_transfer_leg(
        connection,
        event_id="transfer-original-in",
        transfer_id="transfer-original",
        kind="transfer_in",
        flock_id=destination_flock_id,
        counterparty_flock_id=source_flock_id,
    )
    connection.execute(
        """
        INSERT INTO population_transfer_postings (
            transfer_id, posted_at, actor_attribution
        ) VALUES ('transfer-original', ?, 'self_reported')
        """,
        (UTC_RECORDED,),
    )
    payload = _transfer_correction_payload(
        operation=operation,
        source_flock_id=source_flock_id,
        destination_flock_id=destination_flock_id,
        quantity=replacement_quantity,
    )
    _insert_population_correction_request(
        connection,
        request_id="transfer-request",
        target_transfer_id="transfer-original",
        payload=payload,
    )
    _approve_population_correction(
        connection,
        request_id="transfer-request",
        decision_id="transfer-decision",
    )
    return source_flock_id, destination_flock_id


def _insert_transfer_reversals(connection: sqlite3.Connection) -> None:
    for suffix, flock_id in (
        (
            "out",
            connection.execute(
                "SELECT source_flock_id FROM population_transfers "
                "WHERE transfer_id = 'transfer-original'"
            ).fetchone()[0],
        ),
        (
            "in",
            connection.execute(
                "SELECT destination_flock_id FROM population_transfers "
                "WHERE transfer_id = 'transfer-original'"
            ).fetchone()[0],
        ),
    ):
        _insert_event(
            connection,
            event_id=f"transfer-reversal-{suffix}",
            flock_id=flock_id,
            quantity=3,
            event_kind="reversal",
            correction_decision_id="transfer-decision",
            reversal_of_event_id=f"transfer-original-{suffix}",
            reason="Cancel paired transfer",
        )
        _insert_correction_effect(
            connection,
            effect_id=f"transfer-reversal-effect-{suffix}",
            decision_id="transfer-decision",
            request_id="transfer-request",
            effect_kind="transfer_reversal",
            target_event_id=f"transfer-original-{suffix}",
            target_transfer_id="transfer-original",
            result_event_id=f"transfer-reversal-{suffix}",
        )


def _mortality_correction_payload(
    *, quantity: int, aggregate_total: int, include_old_event: bool = True
) -> str:
    return json.dumps(
        {
            "version": 1,
            "operation": "mortality_correction",
            "target_aggregate_revision_id": "aggregate-old",
            "target_contribution_revision_id": "contribution-revision-old",
            "replacement_contribution_revision_id": "contribution-revision-new",
            "replacement_quantity": quantity,
            "replacement_aggregate_revision_id": "aggregate-new",
            "replacement_aggregate_total": aggregate_total,
            "aggregation_policy_version": POLICY_VERSION,
            "aggregation_policy_hash": POLICY_DEFINITION_HASH,
            "membership_manifest_hash": (
                "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
            ),
            "old_event_id": "mortality-event-old" if include_old_event else None,
            "reversal_event_id": (
                "mortality-event-reversal" if include_old_event else None
            ),
            "replacement_event_id": (
                "mortality-event-new" if include_old_event and quantity > 0 else None
            ),
        },
        separators=(",", ":"),
    )


def _mortality_correction_fixture(
    connection: sqlite3.Connection,
    *,
    payload_quantity: int = 3,
    replacement_quantity: int = 3,
    aggregate_total: int = 3,
    include_new_membership: bool = True,
    include_old_event: bool = True,
    advance_contribution_pointer: bool = True,
    advance_aggregate_pointer: bool = True,
) -> None:
    farm_id, flock_id, daily_record_id = _insert_farm_and_flock(connection, mortality=2)
    _insert_timezone(connection, farm_id)
    _insert_opening(connection, flock_id)
    period_start = "2026-01-02T00:00:00.000000Z"
    period_end = "2026-01-03T00:00:00.000000Z"
    _insert_revision(
        connection,
        revision_id="aggregate-old",
        daily_record_id=daily_record_id,
        period_start=period_start,
        period_end=period_end,
        timezone="UTC",
        mortality=2,
    )
    connection.execute(
        """
        INSERT INTO daily_record_mortality_current (daily_record_id, revision_id)
        VALUES (?, 'aggregate-old')
        """,
        (daily_record_id,),
    )
    connection.execute(
        """
        INSERT INTO daily_mortality_contributions (
            contribution_id, daily_record_id, source_namespace, recorded_at,
            actor_attribution
        ) VALUES ('contribution-1', ?, 'farm_report', ?, 'self_reported')
        """,
        (daily_record_id, UTC_RECORDED),
    )
    connection.execute(
        """
        INSERT INTO daily_mortality_contribution_revisions (
            revision_id, contribution_id, daily_record_id, revision_number,
            status, reported_quantity, recorded_at, actor_attribution
        ) VALUES (
            'contribution-revision-old', 'contribution-1', ?, 1,
            'reported', 2, ?, 'self_reported'
        )
        """,
        (daily_record_id, UTC_RECORDED),
    )
    connection.execute(
        """
        INSERT INTO daily_mortality_contribution_current (
            contribution_id, daily_record_id, revision_id
        ) VALUES ('contribution-1', ?, 'contribution-revision-old')
        """,
        (daily_record_id,),
    )
    connection.execute(
        """
        INSERT INTO daily_mortality_aggregate_memberships (
            daily_record_id, aggregate_revision_id, contribution_revision_id,
            disposition
        ) VALUES (?, 'aggregate-old', 'contribution-revision-old', 'additive')
        """,
        (daily_record_id,),
    )
    if include_old_event:
        _insert_event(
            connection,
            event_id="mortality-event-old",
            flock_id=flock_id,
            quantity=2,
            event_kind="mortality",
            daily_record_id=daily_record_id,
            revision_id="aggregate-old",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
            ledger_origin="canonical",
            canonical_contribution_revision_id="contribution-revision-old",
            canonical_aggregate_revision_id="aggregate-old",
        )
    _insert_population_correction_request(
        connection,
        request_id="mortality-request",
        target_mortality_revision_id="aggregate-old",
        payload=_mortality_correction_payload(
            quantity=payload_quantity,
            aggregate_total=aggregate_total,
            include_old_event=include_old_event,
        ),
    )
    _insert_revision(
        connection,
        revision_id="aggregate-new",
        daily_record_id=daily_record_id,
        revision_number=2,
        previous_revision_id="aggregate-old",
        period_start=period_start,
        period_end=period_end,
        timezone="UTC",
        mortality=aggregate_total,
    )
    _approve_population_correction(
        connection,
        request_id="mortality-request",
        decision_id="mortality-decision",
        old_mortality_revision_id="aggregate-old",
        new_mortality_revision_id="aggregate-new",
    )
    connection.execute(
        """
        INSERT INTO daily_mortality_contribution_revisions (
            revision_id, contribution_id, daily_record_id, revision_number,
            status, reported_quantity, recorded_at, actor_attribution,
            previous_revision_id, correction_decision_id
        ) VALUES (
            'contribution-revision-new', 'contribution-1', ?, 2,
            'reported', ?, ?, 'self_reported',
            'contribution-revision-old', 'mortality-decision'
        )
        """,
        (daily_record_id, replacement_quantity, UTC_RECORDED),
    )
    if advance_contribution_pointer:
        connection.execute(
            """
            UPDATE daily_mortality_contribution_current
            SET revision_id = 'contribution-revision-new'
            WHERE contribution_id = 'contribution-1'
            """
        )
    if include_new_membership:
        connection.execute(
            """
            INSERT INTO daily_mortality_aggregate_memberships (
                daily_record_id, aggregate_revision_id,
                contribution_revision_id, disposition
            ) VALUES (?, 'aggregate-new', 'contribution-revision-new', 'additive')
            """,
            (daily_record_id,),
        )
    connection.execute(
        "UPDATE daily_records SET mortality = ? WHERE id = ?",
        (aggregate_total, daily_record_id),
    )
    if advance_aggregate_pointer:
        connection.execute(
            """
            UPDATE daily_record_mortality_current
            SET revision_id = 'aggregate-new'
            WHERE daily_record_id = ?
            """,
            (daily_record_id,),
        )
    if include_old_event:
        _insert_event(
            connection,
            event_id="mortality-event-reversal",
            flock_id=flock_id,
            quantity=2,
            event_kind="reversal",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
            correction_decision_id="mortality-decision",
            reversal_of_event_id="mortality-event-old",
            reason="Corrected mortality report",
        )
    if include_new_membership and include_old_event and replacement_quantity > 0:
        _insert_event(
            connection,
            event_id="mortality-event-new",
            flock_id=flock_id,
            quantity=replacement_quantity,
            event_kind="mortality",
            daily_record_id=daily_record_id,
            revision_id="aggregate-new",
            period_start=period_start,
            period_end=period_end,
            reporting_date="2026-01-02",
            timezone="UTC",
            correction_decision_id="mortality-decision",
            ledger_origin="canonical",
            canonical_contribution_revision_id="contribution-revision-new",
            canonical_aggregate_revision_id="aggregate-new",
        )
    _insert_correction_effect(
        connection,
        effect_id="mortality-effect-revision",
        decision_id="mortality-decision",
        request_id="mortality-request",
        effect_kind="contribution_revision",
        target_revision_id="contribution-revision-old",
        result_revision_id="contribution-revision-new",
    )
    if include_old_event:
        _insert_correction_effect(
            connection,
            effect_id="mortality-effect-reversal",
            decision_id="mortality-decision",
            request_id="mortality-request",
            effect_kind="event_reversal",
            target_event_id="mortality-event-old",
            result_event_id="mortality-event-reversal",
        )
    if include_new_membership and include_old_event and replacement_quantity > 0:
        _insert_correction_effect(
            connection,
            effect_id="mortality-effect-replacement",
            decision_id="mortality-decision",
            request_id="mortality-request",
            effect_kind="event_replacement",
            target_event_id="mortality-event-old",
            result_event_id="mortality-event-new",
        )


def test_mortality_correction_requires_exact_aggregate_membership_and_completes(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(connection)
        _complete_population_correction(
            connection,
            decision_id="mortality-decision",
            completion_kind="mortality_correction",
            effect_count=3,
        )
        assert tuple(
            connection.execute(
                """
            SELECT membership.daily_record_id, membership.disposition
            FROM daily_mortality_aggregate_memberships AS membership
            WHERE membership.aggregate_revision_id = 'aggregate-new'
              AND membership.contribution_revision_id =
                  'contribution-revision-new'
            """
            ).fetchone()
        ) == (1, "additive")
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers "
                "WHERE decision_id = 'mortality-decision'"
            ).fetchone()[0]
            == 1
        )


def test_mortality_correction_rejects_missing_successor_membership(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(connection, include_new_membership=False)
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id="mortality-decision",
                completion_kind="mortality_correction",
                effect_count=2,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )


def test_mortality_correction_rejects_unapproved_replacement_quantity(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(
            connection,
            payload_quantity=3,
            replacement_quantity=4,
            aggregate_total=4,
        )
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id="mortality-decision",
                completion_kind="mortality_correction",
                effect_count=3,
            )


def test_mortality_correction_completes_without_linked_population_event(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(connection, include_old_event=False)
        _complete_population_correction(
            connection,
            decision_id="mortality-decision",
            completion_kind="mortality_correction",
            effect_count=1,
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 1
        )


def test_zero_quantity_mortality_correction_completes_without_new_event(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(
            connection, payload_quantity=0, replacement_quantity=0, aggregate_total=0
        )
        _complete_population_correction(
            connection,
            decision_id="mortality-decision",
            completion_kind="mortality_correction",
            effect_count=2,
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE event_id = 'mortality-event-new'"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize("stale_state", ["contribution", "aggregate", "projection"])
def test_mortality_correction_rejects_stale_current_state(
    tmp_path: Path, monkeypatch, stale_state: str
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(
            connection,
            include_old_event=stale_state == "projection",
            advance_contribution_pointer=stale_state != "contribution",
            advance_aggregate_pointer=stale_state != "aggregate",
        )
        if stale_state == "projection":
            connection.execute(
                "UPDATE daily_records SET mortality = 2 WHERE id = "
                "(SELECT daily_record_id FROM daily_mortality_aggregate_revisions "
                "WHERE revision_id = 'aggregate-new')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            _complete_population_correction(
                connection,
                decision_id="mortality-decision",
                completion_kind="mortality_correction",
                effect_count=3,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )


def test_mortality_correction_rejects_wrong_successor_membership(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _mortality_correction_fixture(connection, include_new_membership=False)
        connection.execute(
            "INSERT INTO daily_mortality_aggregate_memberships "
            "(daily_record_id, aggregate_revision_id, contribution_revision_id, "
            "disposition) VALUES ((SELECT daily_record_id FROM "
            "daily_mortality_aggregate_revisions WHERE revision_id = 'aggregate-new'), "
            "'aggregate-new', 'contribution-revision-old', 'additive')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            _complete_population_correction(
                connection,
                decision_id="mortality-decision",
                completion_kind="mortality_correction",
                effect_count=3,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )


def test_event_reversal_is_valid_but_cannot_complete_without_replacement(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        flock_id, request_id, decision_id = _event_correction_fixture(connection)
        _insert_correction_effect(
            connection,
            effect_id="effect-reversal-only",
            decision_id=decision_id,
            request_id=request_id,
            effect_kind="event_reversal",
            target_event_id="event-original",
            result_event_id="event-reversal",
        )
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id=decision_id,
                completion_kind="event_correction",
                effect_count=1,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )
        assert flock_id > 0


def test_event_correction_completes_with_exact_reversal_and_replacement(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        flock_id, request_id, decision_id = _event_correction_fixture(
            connection,
            payload=_event_correction_payload(1, quantity=7),
        )
        _insert_event_correction_replacement(connection, flock_id=flock_id)
        _insert_event_correction_effects(connection, request_id=request_id)
        _complete_population_correction(
            connection,
            decision_id=decision_id,
            completion_kind="event_correction",
            effect_count=2,
        )
        assert (
            connection.execute(
                "SELECT effect_count FROM population_correction_completion_markers "
                "WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()[0]
            == 2
        )


def test_event_correction_rejects_effect_for_an_unrelated_target(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        flock_id, request_id, decision_id = _event_correction_fixture(connection)
        _insert_event(
            connection,
            event_id="unrelated-event",
            flock_id=flock_id,
            event_kind="sale",
            quantity=9,
        )
        _insert_event_correction_replacement(connection, flock_id=flock_id)
        _insert_event_correction_effects(
            connection, replacement_target="unrelated-event"
        )
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id=decision_id,
                completion_kind="event_correction",
                effect_count=2,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )
        assert request_id == "event-request"


def test_duplicate_event_correction_effect_is_rejected(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        flock_id, request_id, decision_id = _event_correction_fixture(connection)
        _insert_event_correction_replacement(connection, flock_id=flock_id)
        _insert_event_correction_effects(connection, request_id=request_id)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            _insert_correction_effect(
                connection,
                effect_id="duplicate-reversal-effect",
                decision_id=decision_id,
                request_id=request_id,
                effect_kind="event_reversal",
                target_event_id="event-original",
                result_event_id="event-reversal",
            )


def test_event_correction_rejects_replacement_that_differs_from_request_payload(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        flock_id, _, decision_id = _event_correction_fixture(
            connection,
            payload=_event_correction_payload(1, quantity=6),
        )
        _insert_event_correction_replacement(connection, flock_id=flock_id, quantity=7)
        _insert_event_correction_effects(connection)
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id=decision_id,
                completion_kind="event_correction",
                effect_count=2,
            )


def test_event_correction_rejects_payload_for_another_target(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        flock_id, _, decision_id = _event_correction_fixture(
            connection,
            payload=_event_correction_payload(
                1,
                quantity=7,
                target_event_id="unrelated-event",
            ),
        )
        _insert_event(
            connection,
            event_id="unrelated-event",
            flock_id=flock_id,
            event_kind="sale",
            quantity=9,
        )
        _insert_event_correction_replacement(connection, flock_id=flock_id)
        _insert_event_correction_effects(connection)
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id=decision_id,
                completion_kind="event_correction",
                effect_count=2,
            )


@pytest.mark.parametrize(
    ("target_event", "leg"),
    [("transfer-original-out", "out"), ("transfer-original-in", "in")],
)
def test_event_correction_cannot_authorize_transfer_leg_reversal(
    tmp_path: Path, monkeypatch, target_event: str, leg: str
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        source_id, destination_id = _transfer_correction_fixture(connection)
        flock_id = source_id if leg == "out" else destination_id
        request_id = f"event-request-{leg}"
        with pytest.raises(sqlite3.IntegrityError, match="transfer legs"):
            _insert_population_correction_request(
                connection,
                request_id=request_id,
                target_event_id=target_event,
                payload=_event_correction_payload(
                    flock_id, quantity=4, target_event_id=target_event
                ),
            )


def test_transfer_correction_cannot_complete_as_event_correction(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _transfer_correction_fixture(connection)
        _insert_transfer_reversals(connection)
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id="transfer-decision",
                completion_kind="event_correction",
                effect_count=2,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )


def test_transfer_cancellation_requires_and_accepts_both_exact_reversals(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _transfer_correction_fixture(connection)
        _insert_transfer_reversals(connection)
        _complete_population_correction(
            connection,
            decision_id="transfer-decision",
            completion_kind="transfer_cancellation",
            effect_count=2,
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_effects "
                "WHERE decision_id = 'transfer-decision' "
                "AND effect_kind = 'transfer_reversal'"
            ).fetchone()[0]
            == 2
        )


def test_transfer_correction_rejects_one_sided_reversal(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _transfer_correction_fixture(connection)
        _insert_event(
            connection,
            event_id="transfer-reversal-out",
            flock_id=connection.execute(
                "SELECT source_flock_id FROM population_transfers "
                "WHERE transfer_id = 'transfer-original'"
            ).fetchone()[0],
            quantity=3,
            event_kind="reversal",
            correction_decision_id="transfer-decision",
            reversal_of_event_id="transfer-original-out",
            reason="Cancel paired transfer",
        )
        _insert_correction_effect(
            connection,
            effect_id="transfer-reversal-effect-out",
            decision_id="transfer-decision",
            request_id="transfer-request",
            effect_kind="transfer_reversal",
            target_event_id="transfer-original-out",
            target_transfer_id="transfer-original",
            result_event_id="transfer-reversal-out",
        )
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id="transfer-decision",
                completion_kind="transfer_cancellation",
                effect_count=1,
            )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers"
            ).fetchone()[0]
            == 0
        )


def test_transfer_replacement_requires_two_reversals_and_two_posted_legs(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        source_flock_id, destination_flock_id = _transfer_correction_fixture(
            connection, operation="transfer_replacement"
        )
        _insert_transfer_reversals(connection)
        _insert_transfer(
            connection,
            "transfer-replacement",
            source_flock_id,
            destination_flock_id,
            quantity=2,
            correction_decision_id="transfer-decision",
        )
        for suffix, kind, flock_id, counterparty in (
            ("out", "transfer_out", source_flock_id, destination_flock_id),
            ("in", "transfer_in", destination_flock_id, source_flock_id),
        ):
            _insert_transfer_leg(
                connection,
                event_id=f"transfer-replacement-{suffix}",
                transfer_id="transfer-replacement",
                kind=kind,
                flock_id=flock_id,
                counterparty_flock_id=counterparty,
                quantity=2,
                correction_decision_id="transfer-decision",
            )
            original_id = f"transfer-original-{suffix}"
            _insert_correction_effect(
                connection,
                effect_id=f"transfer-replacement-effect-{suffix}",
                decision_id="transfer-decision",
                request_id="transfer-request",
                effect_kind="transfer_replacement",
                target_event_id=original_id,
                target_transfer_id="transfer-original",
                result_event_id=f"transfer-replacement-{suffix}",
                result_transfer_id="transfer-replacement",
            )
        connection.execute(
            """
            INSERT INTO population_transfer_postings (
                transfer_id, posted_at, actor_attribution
            ) VALUES ('transfer-replacement', ?, 'self_reported')
            """,
            (UTC_RECORDED,),
        )
        _complete_population_correction(
            connection,
            decision_id="transfer-decision",
            completion_kind="transfer_replacement",
            effect_count=4,
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_completion_markers "
                "WHERE decision_id = 'transfer-decision'"
            ).fetchone()[0]
            == 1
        )


def test_transfer_replacement_rejects_missing_leg(tmp_path: Path, monkeypatch) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        source_flock_id, destination_flock_id = _transfer_correction_fixture(
            connection,
            operation="transfer_replacement",
            replacement_quantity=2,
        )
        _insert_transfer_reversals(connection)
        _insert_transfer(
            connection,
            "transfer-replacement",
            source_flock_id,
            destination_flock_id,
            quantity=2,
            correction_decision_id="transfer-decision",
        )
        _insert_transfer_leg(
            connection,
            event_id="transfer-replacement-out",
            transfer_id="transfer-replacement",
            kind="transfer_out",
            flock_id=source_flock_id,
            counterparty_flock_id=destination_flock_id,
            quantity=2,
            correction_decision_id="transfer-decision",
        )
        _insert_correction_effect(
            connection,
            effect_id="transfer-replacement-effect-out",
            decision_id="transfer-decision",
            request_id="transfer-request",
            effect_kind="transfer_replacement",
            target_event_id="transfer-original-out",
            target_transfer_id="transfer-original",
            result_event_id="transfer-replacement-out",
            result_transfer_id="transfer-replacement",
        )
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id="transfer-decision",
                completion_kind="transfer_replacement",
                effect_count=3,
            )


def test_transfer_replacement_rejects_values_outside_approved_payload(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        source_flock_id, destination_flock_id = _transfer_correction_fixture(
            connection,
            operation="transfer_replacement",
            replacement_quantity=4,
        )
        _insert_transfer_reversals(connection)
        _insert_transfer(
            connection,
            "transfer-replacement",
            source_flock_id,
            destination_flock_id,
            quantity=2,
            correction_decision_id="transfer-decision",
        )
        for suffix, kind, flock_id, counterparty in (
            ("out", "transfer_out", source_flock_id, destination_flock_id),
            ("in", "transfer_in", destination_flock_id, source_flock_id),
        ):
            _insert_transfer_leg(
                connection,
                event_id=f"transfer-replacement-{suffix}",
                transfer_id="transfer-replacement",
                kind=kind,
                flock_id=flock_id,
                counterparty_flock_id=counterparty,
                quantity=2,
                correction_decision_id="transfer-decision",
            )
            _insert_correction_effect(
                connection,
                effect_id=f"transfer-replacement-effect-{suffix}",
                decision_id="transfer-decision",
                request_id="transfer-request",
                effect_kind="transfer_replacement",
                target_event_id=f"transfer-original-{suffix}",
                target_transfer_id="transfer-original",
                result_event_id=f"transfer-replacement-{suffix}",
                result_transfer_id="transfer-replacement",
            )
        connection.execute(
            """
            INSERT INTO population_transfer_postings (
                transfer_id, posted_at, actor_attribution
            ) VALUES ('transfer-replacement', ?, 'self_reported')
            """,
            (UTC_RECORDED,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="correction completion"):
            _complete_population_correction(
                connection,
                decision_id="transfer-decision",
                completion_kind="transfer_replacement",
                effect_count=4,
            )


def test_correction_effects_and_marker_roll_back_together_on_failure(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    with _connect() as connection:
        runner.migrate(connection)
        _transfer_correction_fixture(connection)
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        try:
            _insert_transfer_reversals(connection)
            raise RuntimeError("injected failure before completion")
        except RuntimeError:
            connection.rollback()
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_correction_effects "
                "WHERE decision_id = 'transfer-decision'"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE event_id LIKE 'transfer-reversal-%'"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_transfer_postings "
                "WHERE transfer_id = 'transfer-original'"
            ).fetchone()[0]
            == 1
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_events "
                "WHERE transfer_id = 'transfer-original'"
            ).fetchone()[0]
            == 2
        )


def test_population_migration_ddl_and_registration_roll_back_on_failure(
    tmp_path: Path, monkeypatch
) -> None:
    _initialised_database(tmp_path, monkeypatch)
    registered = runner.MIGRATIONS
    monkeypatch.setattr(runner, "MIGRATIONS", registered[:2])
    with _connect() as connection:
        assert runner.migrate(connection) == ["0001", "0002"]

    population_migration = registered[-1]

    def fail_after_schema_creation(connection: sqlite3.Connection) -> None:
        population_migration.upgrade(connection)
        raise RuntimeError("injected population migration failure")

    monkeypatch.setattr(
        runner,
        "MIGRATIONS",
        (
            *registered[:-1],
            runner.Migration(
                version=population_migration.version,
                name=population_migration.name,
                checksum=population_migration.checksum,
                upgrade=fail_after_schema_creation,
                validate=population_migration.validate,
            ),
        ),
    )
    with _connect() as connection:
        with pytest.raises(RuntimeError, match="injected population migration failure"):
            runner.migrate(connection)

    monkeypatch.setattr(runner, "MIGRATIONS", registered)
    with _connect() as connection:
        assert _population_table_names(connection) == set()
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE version = '0003'"
            ).fetchone()[0]
            == 0
        )
        assert runner.migration_status(connection)["pending_versions"] == [
            "0003",
        ]
