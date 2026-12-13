"""Isolated SQLite feasibility experiments for the H1.1.4 design.

All databases are created below pytest's temporary directory. These tests do
not open the application database or alter production schema/migrations.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from app.database.migrations.versions import (
    add_correction_quality_review,
    add_measurement_observations,
)
from app.database.unit_of_work import UnitOfWork


class UnresolvedEffectiveTie(ValueError):
    """Raised when a calculation would need an unapproved tie-break rule."""


def _connect(path: Path, *, recursive_triggers: bool = True) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=0.15, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(
        "PRAGMA recursive_triggers = {}".format("ON" if recursive_triggers else "OFF")
    )
    return connection


@contextmanager
def _transaction(connection: sqlite3.Connection):
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _create_existing_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE farms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            farm_name TEXT NOT NULL,
            farmer_name TEXT NOT NULL,
            location TEXT,
            phone TEXT,
            email TEXT,
            production_type TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE flocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            farm_id INTEGER NOT NULL,
            flock_name TEXT NOT NULL,
            species TEXT NOT NULL,
            production_type TEXT,
            breed TEXT,
            initial_count INTEGER NOT NULL CHECK (initial_count > 0),
            stocking_date TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (farm_id) REFERENCES farms(id) ON DELETE CASCADE
        );

        CREATE TABLE daily_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            flock_id INTEGER NOT NULL,
            record_date TEXT NOT NULL,
            feed_kg REAL,
            water_litres REAL,
            mortality INTEGER NOT NULL DEFAULT 0,
            average_weight_kg REAL,
            temperature_c REAL,
            humidity_percent REAL,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE CASCADE,
            CHECK (mortality >= 0),
            CHECK (
                humidity_percent IS NULL
                OR (humidity_percent >= 0 AND humidity_percent <= 100)
            )
        );
        """
    )


def _create_legacy_fixture(connection: sqlite3.Connection) -> tuple[int, int, int]:
    farm_id = connection.execute(
        "INSERT INTO farms (farm_name, farmer_name) VALUES ('Farm', 'Operator')"
    ).lastrowid
    flock_id = connection.execute(
        """
        INSERT INTO flocks (farm_id, flock_name, species, initial_count)
        VALUES (?, 'Flock', 'Chicken', 100)
        """,
        (farm_id,),
    ).lastrowid
    daily_record_id = connection.execute(
        """
        INSERT INTO daily_records (flock_id, record_date, mortality)
        VALUES (?, '2026-12-01', 0)
        """,
        (flock_id,),
    ).lastrowid
    return farm_id, flock_id, daily_record_id


def _create_current_child_schema(connection: sqlite3.Connection) -> None:
    add_measurement_observations.upgrade(connection)
    add_correction_quality_review.upgrade(connection)


def _insert_measurement(
    connection: sqlite3.Connection,
    *,
    observation_id: str,
    flock_id: int,
    daily_record_id: int | None,
    supersedes_id: str | None = None,
    value: float = 1.0,
) -> None:
    connection.execute(
        """
        INSERT INTO measurement_observations (
            observation_id, flock_id, daily_record_id, record_date,
            metric_name, value_numeric, unit, recorded_at, source_type,
            quality_status, supersedes_observation_id, correction_reason
        )
        VALUES (?, ?, ?, '2026-12-01', 'feed_kg', ?, 'kg',
                '2026-12-01T12:00:00Z', 'manual_entry', 'observed', ?, ?)
        """,
        (
            observation_id,
            flock_id,
            daily_record_id,
            value,
            supersedes_id,
            "Correction" if supersedes_id else None,
        ),
    )


def _create_population_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE mortality_revisions (
            revision_id TEXT PRIMARY KEY NOT NULL,
            daily_record_id INTEGER NOT NULL,
            revision_number INTEGER NOT NULL CHECK (
                typeof(revision_number) = 'integer' AND revision_number > 0
            ),
            reported_mortality INTEGER,
            status TEXT NOT NULL CHECK (
                status IN ('reported', 'missing', 'unavailable')
            ),
            predecessor_revision_id TEXT,
            UNIQUE (daily_record_id, revision_id),
            UNIQUE (daily_record_id, revision_number),
            CHECK (
                (status = 'reported'
                 AND typeof(reported_mortality) = 'integer'
                 AND reported_mortality >= 0)
                OR (status IN ('missing', 'unavailable')
                    AND reported_mortality IS NULL)
            ),
            FOREIGN KEY (daily_record_id)
                REFERENCES daily_records(id) ON DELETE RESTRICT,
            FOREIGN KEY (daily_record_id, predecessor_revision_id)
                REFERENCES mortality_revisions(daily_record_id, revision_id)
                ON DELETE RESTRICT
        );

        CREATE UNIQUE INDEX uq_poc_revision_root
            ON mortality_revisions (daily_record_id)
            WHERE predecessor_revision_id IS NULL;

        CREATE UNIQUE INDEX uq_poc_revision_successor
            ON mortality_revisions (predecessor_revision_id)
            WHERE predecessor_revision_id IS NOT NULL;

        CREATE TRIGGER trg_poc_revision_insert_guard
        BEFORE INSERT ON mortality_revisions
        WHEN EXISTS (
            SELECT 1 FROM mortality_revisions
            WHERE revision_id = NEW.revision_id
               OR (daily_record_id = NEW.daily_record_id
                   AND revision_number = NEW.revision_number)
               OR (NEW.predecessor_revision_id IS NOT NULL
                   AND predecessor_revision_id = NEW.predecessor_revision_id)
               OR (NEW.predecessor_revision_id IS NULL
                   AND daily_record_id = NEW.daily_record_id
                   AND predecessor_revision_id IS NULL)
        )
        BEGIN
            SELECT RAISE(ABORT, 'mortality revisions are append-only');
        END;

        CREATE TRIGGER trg_poc_revision_chain_guard
        BEFORE INSERT ON mortality_revisions
        WHEN (NEW.revision_number = 1 AND NEW.predecessor_revision_id IS NOT NULL)
          OR (NEW.revision_number > 1 AND NOT EXISTS (
                SELECT 1 FROM mortality_revisions predecessor
                WHERE predecessor.daily_record_id = NEW.daily_record_id
                  AND predecessor.revision_id = NEW.predecessor_revision_id
                  AND predecessor.revision_number = NEW.revision_number - 1
          ))
        BEGIN
            SELECT RAISE(ABORT, 'revision must append to the same-record chain');
        END;

        CREATE TRIGGER trg_poc_revision_status_gate
        BEFORE INSERT ON mortality_revisions
        WHEN NEW.status <> 'reported'
        BEGIN
            SELECT RAISE(ABORT, 'missing mortality is disabled until nullable cutover');
        END;

        CREATE TRIGGER trg_poc_revision_no_update
        BEFORE UPDATE ON mortality_revisions
        BEGIN
            SELECT RAISE(ABORT, 'mortality revisions are immutable');
        END;

        CREATE TRIGGER trg_poc_revision_no_delete
        BEFORE DELETE ON mortality_revisions
        BEGIN
            SELECT RAISE(ABORT, 'mortality revisions are immutable');
        END;

        CREATE TRIGGER trg_poc_revision_no_replace
        BEFORE INSERT ON mortality_revisions
        WHEN EXISTS (
            SELECT 1 FROM mortality_revisions
            WHERE revision_id = NEW.revision_id
               OR (daily_record_id = NEW.daily_record_id
                   AND revision_number = NEW.revision_number)
               OR (NEW.predecessor_revision_id IS NOT NULL
                   AND predecessor_revision_id = NEW.predecessor_revision_id)
               OR (NEW.predecessor_revision_id IS NULL
                   AND daily_record_id = NEW.daily_record_id
                   AND predecessor_revision_id IS NULL)
        )
        BEGIN
            SELECT RAISE(ABORT, 'mortality revisions cannot be replaced');
        END;

        CREATE TABLE mortality_current (
            daily_record_id INTEGER PRIMARY KEY,
            revision_id TEXT NOT NULL,
            FOREIGN KEY (daily_record_id)
                REFERENCES daily_records(id) ON DELETE RESTRICT,
            FOREIGN KEY (daily_record_id, revision_id)
                REFERENCES mortality_revisions(daily_record_id, revision_id)
                ON DELETE RESTRICT
        );

        CREATE TRIGGER trg_poc_current_insert_guard
        BEFORE INSERT ON mortality_current
        WHEN NOT EXISTS (
            SELECT 1 FROM mortality_revisions r
            WHERE r.daily_record_id = NEW.daily_record_id
              AND r.revision_id = NEW.revision_id
              AND r.revision_number = 1
              AND r.status = 'reported'
        )
        BEGIN
            SELECT RAISE(ABORT, 'current pointer must identify the revision root');
        END;

        CREATE TRIGGER trg_poc_current_update_guard
        BEFORE UPDATE ON mortality_current
        WHEN NOT EXISTS (
            SELECT 1
            FROM mortality_revisions next
            JOIN mortality_revisions previous
              ON previous.daily_record_id = next.daily_record_id
             AND previous.revision_id = next.predecessor_revision_id
            WHERE next.daily_record_id = NEW.daily_record_id
              AND next.revision_id = NEW.revision_id
              AND previous.revision_id = OLD.revision_id
              AND next.status = 'reported'
        )
        BEGIN
            SELECT RAISE(ABORT, 'current pointer must advance to its successor');
        END;

        CREATE TRIGGER trg_poc_current_insert_projection
        AFTER INSERT ON mortality_current
        BEGIN
            UPDATE daily_records
            SET mortality = (
                SELECT reported_mortality FROM mortality_revisions
                WHERE daily_record_id = NEW.daily_record_id
                  AND revision_id = NEW.revision_id
            )
            WHERE id = NEW.daily_record_id;
        END;

        CREATE TRIGGER trg_poc_current_update_projection
        AFTER UPDATE ON mortality_current
        BEGIN
            UPDATE daily_records
            SET mortality = (
                SELECT reported_mortality FROM mortality_revisions
                WHERE daily_record_id = NEW.daily_record_id
                  AND revision_id = NEW.revision_id
            )
            WHERE id = NEW.daily_record_id;
        END;

        CREATE TRIGGER trg_poc_projection_guard
        BEFORE UPDATE OF mortality ON daily_records
        WHEN EXISTS (
            SELECT 1
            FROM mortality_current c
            JOIN mortality_revisions r
              ON r.daily_record_id = c.daily_record_id
             AND r.revision_id = c.revision_id
            WHERE c.daily_record_id = NEW.id
              AND r.reported_mortality <> NEW.mortality
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'compatibility projection differs from current revision'
            );
        END;

        CREATE TABLE population_events (
            event_id TEXT PRIMARY KEY NOT NULL,
            flock_id INTEGER NOT NULL,
            event_kind TEXT NOT NULL CHECK (
                event_kind IN ('mortality', 'reversal')
            ),
            quantity INTEGER NOT NULL CHECK (
                typeof(quantity) = 'integer' AND quantity > 0
            ),
            daily_record_id INTEGER,
            revision_id TEXT,
            reversal_of_event_id TEXT UNIQUE,
            CHECK (
                (event_kind = 'mortality'
                 AND daily_record_id IS NOT NULL
                 AND revision_id IS NOT NULL
                 AND reversal_of_event_id IS NULL)
                OR (event_kind = 'reversal'
                    AND daily_record_id IS NULL
                    AND revision_id IS NULL
                    AND reversal_of_event_id IS NOT NULL)
            ),
            UNIQUE (daily_record_id, revision_id),
            FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
            FOREIGN KEY (daily_record_id, revision_id)
                REFERENCES mortality_revisions(daily_record_id, revision_id)
                ON DELETE RESTRICT,
            FOREIGN KEY (reversal_of_event_id)
                REFERENCES population_events(event_id) ON DELETE RESTRICT
        );

        CREATE TRIGGER trg_poc_event_no_update
        BEFORE UPDATE ON population_events
        BEGIN
            SELECT RAISE(ABORT, 'population events are immutable');
        END;

        CREATE TRIGGER trg_poc_event_no_delete
        BEFORE DELETE ON population_events
        BEGIN
            SELECT RAISE(ABORT, 'population events are immutable');
        END;

        CREATE TABLE transfers (
            transfer_id TEXT PRIMARY KEY NOT NULL,
            source_flock_id INTEGER NOT NULL,
            destination_flock_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (
                typeof(quantity) = 'integer' AND quantity > 0
            ),
            effective_at TEXT NOT NULL,
            CHECK (source_flock_id <> destination_flock_id),
            FOREIGN KEY (source_flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
            FOREIGN KEY (destination_flock_id) REFERENCES flocks(id) ON DELETE RESTRICT
        );

        CREATE TABLE transfer_legs (
            event_id TEXT PRIMARY KEY NOT NULL,
            transfer_id TEXT NOT NULL,
            event_kind TEXT NOT NULL CHECK (
                event_kind IN ('transfer_out', 'transfer_in')
            ),
            flock_id INTEGER NOT NULL,
            counterparty_flock_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (
                typeof(quantity) = 'integer' AND quantity > 0
            ),
            effective_at TEXT NOT NULL,
            FOREIGN KEY (transfer_id) REFERENCES transfers(transfer_id)
                ON DELETE RESTRICT,
            FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
            FOREIGN KEY (counterparty_flock_id)
                REFERENCES flocks(id) ON DELETE RESTRICT
        );

        CREATE UNIQUE INDEX uq_poc_transfer_kind
            ON transfer_legs (transfer_id, event_kind);

        CREATE TRIGGER trg_poc_transfer_leg_guard
        BEFORE INSERT ON transfer_legs
        WHEN EXISTS (
            SELECT 1 FROM transfer_postings p
            WHERE p.transfer_id = NEW.transfer_id
        )
        BEGIN
            SELECT RAISE(ABORT, 'posted transfer legs are immutable');
        END;

        CREATE TABLE transfer_postings (
            transfer_id TEXT PRIMARY KEY NOT NULL,
            posted_at TEXT NOT NULL,
            FOREIGN KEY (transfer_id) REFERENCES transfers(transfer_id)
                ON DELETE RESTRICT
        );

        CREATE TRIGGER trg_poc_transfer_posting_guard
        BEFORE INSERT ON transfer_postings
        WHEN (SELECT count(*) FROM transfer_legs
              WHERE transfer_id = NEW.transfer_id) <> 2
          OR NOT EXISTS (
              SELECT 1
              FROM transfers t
              JOIN transfer_legs outgoing
                ON outgoing.transfer_id = t.transfer_id
               AND outgoing.event_kind = 'transfer_out'
              JOIN transfer_legs incoming
                ON incoming.transfer_id = t.transfer_id
               AND incoming.event_kind = 'transfer_in'
              WHERE t.transfer_id = NEW.transfer_id
                AND outgoing.flock_id = t.source_flock_id
                AND outgoing.counterparty_flock_id = t.destination_flock_id
                AND incoming.flock_id = t.destination_flock_id
                AND incoming.counterparty_flock_id = t.source_flock_id
                AND outgoing.quantity = t.quantity
                AND incoming.quantity = t.quantity
                AND outgoing.effective_at = t.effective_at
                AND incoming.effective_at = t.effective_at
          )
        BEGIN
            SELECT RAISE(ABORT, 'transfer must have exactly two matching legs');
        END;

        CREATE TABLE transfer_reversal_legs (
            reversal_event_id TEXT PRIMARY KEY NOT NULL,
            correction_id TEXT NOT NULL,
            original_event_id TEXT NOT NULL UNIQUE,
            flock_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL CHECK (
                typeof(quantity) = 'integer' AND quantity > 0
            ),
            effective_at TEXT NOT NULL,
            FOREIGN KEY (original_event_id) REFERENCES transfer_legs(event_id)
                ON DELETE RESTRICT,
            FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE RESTRICT
        );

        CREATE TABLE transfer_correction_postings (
            correction_id TEXT PRIMARY KEY NOT NULL,
            transfer_id TEXT NOT NULL,
            FOREIGN KEY (transfer_id) REFERENCES transfers(transfer_id)
                ON DELETE RESTRICT
        );

        CREATE TRIGGER trg_poc_transfer_correction_guard
        BEFORE INSERT ON transfer_correction_postings
        WHEN (SELECT count(*) FROM transfer_reversal_legs
              WHERE correction_id = NEW.correction_id) <> 2
          OR NOT EXISTS (
              SELECT 1
              FROM transfers t
              JOIN transfer_legs original_out
                ON original_out.transfer_id = t.transfer_id
               AND original_out.event_kind = 'transfer_out'
              JOIN transfer_legs original_in
                ON original_in.transfer_id = t.transfer_id
               AND original_in.event_kind = 'transfer_in'
              JOIN transfer_reversal_legs reversal_out
                ON reversal_out.original_event_id = original_out.event_id
               AND reversal_out.correction_id = NEW.correction_id
              JOIN transfer_reversal_legs reversal_in
                ON reversal_in.original_event_id = original_in.event_id
               AND reversal_in.correction_id = NEW.correction_id
              WHERE t.transfer_id = NEW.transfer_id
                AND reversal_out.flock_id = original_out.flock_id
                AND reversal_in.flock_id = original_in.flock_id
                AND reversal_out.quantity = original_out.quantity
                AND reversal_in.quantity = original_in.quantity
                AND reversal_out.effective_at = original_out.effective_at
                AND reversal_in.effective_at = original_in.effective_at
          )
        BEGIN
            SELECT RAISE(ABORT, 'transfer correction requires both exact reversals');
        END;
        """
    )


def _insert_revision(
    connection: sqlite3.Connection,
    *,
    revision_id: str,
    daily_record_id: int,
    revision_number: int,
    mortality: int | None,
    status: str = "reported",
    predecessor: str | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO mortality_revisions (
            revision_id, daily_record_id, revision_number,
            reported_mortality, status, predecessor_revision_id
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            revision_id,
            daily_record_id,
            revision_number,
            mortality,
            status,
            predecessor,
        ),
    )


def _population_balance(connection: sqlite3.Connection, flock_id: int) -> int:
    rows = connection.execute(
        """
        SELECT e.event_id, e.event_kind, e.quantity, e.reversal_of_event_id
        FROM population_events e
        WHERE e.flock_id = ?
        ORDER BY e.event_id
        """,
        (flock_id,),
    ).fetchall()
    reversed_ids = {
        row["reversal_of_event_id"] for row in rows if row["event_kind"] == "reversal"
    }
    return sum(
        row["quantity"]
        for row in rows
        if row["event_kind"] == "mortality" and row["event_id"] not in reversed_ids
    )


def _validated_balance(events: list[tuple[str, int]]) -> int:
    if len({effective_at for effective_at, _ in events}) != len(events):
        raise UnresolvedEffectiveTie(
            "same-effective-time precedence is not defined by this PoC"
        )
    balance = 0
    for _, delta in sorted(events, key=lambda event: event[0]):
        balance += delta
        if balance < 0:
            raise ValueError("population would become negative")
    return balance


def _utc_bounds(reporting_date: date, timezone: ZoneInfo) -> tuple[datetime, datetime]:
    start_local = datetime.combine(reporting_date, time.min, tzinfo=timezone)
    next_local = datetime.combine(
        reporting_date + timedelta(days=1), time.min, tzinfo=timezone
    )
    return start_local.astimezone(UTC), next_local.astimezone(UTC)


def _resolve_local_wall_time(value: datetime, timezone: ZoneInfo) -> datetime:
    if value.tzinfo is not None:
        raise ValueError("expected a naive local wall time")
    valid: dict[timedelta | None, datetime] = {}
    for fold in (0, 1):
        candidate = value.replace(tzinfo=timezone, fold=fold)
        round_trip = candidate.astimezone(UTC).astimezone(timezone)
        if round_trip.replace(tzinfo=None) == value:
            valid[candidate.utcoffset()] = candidate
    if not valid:
        raise ValueError("nonexistent local wall time")
    if len(valid) > 1:
        raise ValueError("ambiguous local wall time")
    return next(iter(valid.values()))


def _perform_daily_records_rebuild(
    connection: sqlite3.Connection,
    old_sequence_value: int,
    *,
    inject_failure: bool = False,
) -> None:
    connection.execute(
        """
        CREATE TABLE daily_records_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            flock_id INTEGER NOT NULL,
            record_date TEXT NOT NULL,
            feed_kg REAL,
            water_litres REAL,
            mortality INTEGER CHECK (mortality >= 0),
            average_weight_kg REAL,
            temperature_c REAL,
            humidity_percent REAL,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE CASCADE,
            CHECK (
                humidity_percent IS NULL
                OR (humidity_percent >= 0 AND humidity_percent <= 100)
            )
        )
        """
    )
    connection.execute(
        """
        INSERT INTO daily_records_new (
            id, flock_id, record_date, feed_kg, water_litres, mortality,
            average_weight_kg, temperature_c, humidity_percent, notes, created_at
        )
        SELECT id, flock_id, record_date, feed_kg, water_litres, mortality,
               average_weight_kg, temperature_c, humidity_percent, notes, created_at
        FROM daily_records
        """
    )
    connection.execute("DROP TABLE daily_records")
    if inject_failure:
        raise RuntimeError("injected rebuild failure after dropping parent")
    connection.execute("ALTER TABLE daily_records_new RENAME TO daily_records")
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_daily_records_id_flock
        ON daily_records (id, flock_id)
        """
    )
    connection.execute(
        """
        UPDATE sqlite_sequence
        SET seq = MAX(seq, ?)
        WHERE name = 'daily_records'
        """,
        (old_sequence_value,),
    )
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise RuntimeError("foreign-key violations after table rebuild")


def _rebuild_daily_records_nullable(
    connection: sqlite3.Connection, *, inject_failure: bool = False
) -> None:
    if connection.in_transaction:
        raise RuntimeError("foreign keys must be disabled before the transaction")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("foreign keys must be enabled before the rebuild protocol")
    old_sequence = connection.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'daily_records'"
    ).fetchone()
    old_sequence_value = old_sequence[0] if old_sequence else 0

    connection.execute("PRAGMA foreign_keys = OFF")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 0:
        raise RuntimeError("foreign keys could not be disabled before transaction")
    try:
        connection.execute("BEGIN IMMEDIATE")
        _perform_daily_records_rebuild(
            connection,
            old_sequence_value,
            inject_failure=inject_failure,
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")

    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("foreign keys were not restored after rebuild")
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise RuntimeError("foreign-key check failed after re-enabling enforcement")


def _rebuild_daily_records_deferred_fk(
    connection: sqlite3.Connection,
) -> None:
    if not connection.in_transaction:
        raise RuntimeError("runner-style rebuild must be transactional")
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("runner-style connection must have foreign keys enabled")
    old_sequence = connection.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'daily_records'"
    ).fetchone()
    connection.execute("PRAGMA defer_foreign_keys = ON")
    _perform_daily_records_rebuild(
        connection,
        old_sequence[0] if old_sequence else 0,
    )


@pytest.fixture
def isolated_connection(tmp_path: Path):
    connection = _connect(tmp_path / "h1-1-poc.sqlite3")
    _create_existing_schema(connection)
    _create_current_child_schema(connection)
    yield connection
    connection.close()


def test_each_poc_connection_enables_foreign_keys_and_recursive_triggers(
    tmp_path: Path,
) -> None:
    path = tmp_path / "pragma-connections.sqlite3"
    for _ in range(2):
        connection = _connect(path)
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA recursive_triggers").fetchone()[0] == 1
        connection.close()


def test_foreign_keys_reject_invalid_reference_and_restrict_parent_delete(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    _, flock_id, daily_record_id = _create_legacy_fixture(connection)
    _insert_measurement(
        connection,
        observation_id="obs-linked",
        flock_id=flock_id,
        daily_record_id=daily_record_id,
    )

    with pytest.raises(sqlite3.IntegrityError):
        _insert_measurement(
            connection,
            observation_id="obs-invalid-flock",
            flock_id=99999,
            daily_record_id=None,
        )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM daily_records WHERE id = ?", (daily_record_id,))
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert (
        connection.execute(
            "SELECT count(*) FROM measurement_observations WHERE observation_id = ?",
            ("obs-linked",),
        ).fetchone()[0]
        == 1
    )


def test_transaction_commit_rollback_and_begin_immediate_locking(
    tmp_path: Path,
) -> None:
    path = tmp_path / "transactions.sqlite3"
    first = _connect(path)
    second = _connect(path)
    first.execute("CREATE TABLE writes (value TEXT PRIMARY KEY)")
    first.commit()

    with _transaction(first):
        first.execute("INSERT INTO writes VALUES ('committed')")
    assert [tuple(row) for row in first.execute("SELECT value FROM writes")] == [
        ("committed",)
    ]

    with pytest.raises(RuntimeError, match="abort"):
        with _transaction(first):
            first.execute("INSERT INTO writes VALUES ('rolled-back')")
            raise RuntimeError("abort")
    assert (
        first.execute(
            "SELECT count(*) FROM writes WHERE value = 'rolled-back'"
        ).fetchone()[0]
        == 0
    )

    first.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        second.execute("BEGIN IMMEDIATE")
    first.rollback()
    with _transaction(second):
        second.execute("INSERT INTO writes VALUES ('second-writer')")
    assert second.execute("SELECT count(*) FROM writes").fetchone()[0] == 2
    first.close()
    second.close()


def test_existing_unit_of_work_shares_connection_and_rolls_back(
    tmp_path: Path,
) -> None:
    path = tmp_path / "existing-unit-of-work.sqlite3"
    setup = _connect(path)
    _create_existing_schema(setup)
    setup.close()

    def factory() -> sqlite3.Connection:
        return _connect(path)

    with UnitOfWork(connection_factory=factory) as unit_of_work:
        shared = unit_of_work.connection
        assert shared.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert unit_of_work.farms._connection is shared
        assert unit_of_work.flocks._connection is shared
        assert unit_of_work.daily_records._connection is shared
        shared.execute(
            "INSERT INTO farms (farm_name, farmer_name) VALUES ('Committed', 'A')"
        )

    with pytest.raises(RuntimeError, match="abort"):
        with UnitOfWork(connection_factory=factory) as unit_of_work:
            unit_of_work.connection.execute(
                "INSERT INTO farms (farm_name, farmer_name) VALUES ('Rolled back', 'B')"
            )
            raise RuntimeError("abort")

    verify = _connect(path)
    assert [
        row[0] for row in verify.execute("SELECT farm_name FROM farms ORDER BY id")
    ] == ["Committed"]
    verify.close()


@pytest.mark.parametrize("recursive_triggers", [False, True])
def test_before_insert_collision_guard_protects_history_from_replace(
    tmp_path: Path, recursive_triggers: bool
) -> None:
    connection = _connect(
        tmp_path / "collision-guard.sqlite3",
        recursive_triggers=recursive_triggers,
    )
    connection.executescript(
        """
        CREATE TABLE protected_history (
            history_id TEXT PRIMARY KEY,
            source_identity TEXT NOT NULL UNIQUE,
            value TEXT NOT NULL
        );
        CREATE TRIGGER protected_no_update
        BEFORE UPDATE ON protected_history
        BEGIN SELECT RAISE(ABORT, 'immutable'); END;
        CREATE TRIGGER protected_no_delete
        BEFORE DELETE ON protected_history
        BEGIN SELECT RAISE(ABORT, 'immutable'); END;
        CREATE TRIGGER protected_no_replace
        BEFORE INSERT ON protected_history
        WHEN EXISTS (
            SELECT 1 FROM protected_history
            WHERE history_id = NEW.history_id
               OR source_identity = NEW.source_identity
        )
        BEGIN SELECT RAISE(ABORT, 'immutable'); END;
        """
    )
    connection.execute(
        "INSERT INTO protected_history VALUES ('h1', 'source-1', 'original')"
    )
    for statement in (
        "UPDATE protected_history SET value = 'changed' WHERE history_id = 'h1'",
        "DELETE FROM protected_history WHERE history_id = 'h1'",
        """
        INSERT OR REPLACE INTO protected_history
        VALUES ('h1', 'source-1', 'replacement')
        """,
        """
        INSERT OR REPLACE INTO protected_history
        VALUES ('h2', 'source-1', 'replacement')
        """,
    ):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement)
    assert tuple(
        connection.execute(
            "SELECT history_id, source_identity, value FROM protected_history"
        ).fetchone()
    ) == ("h1", "source-1", "original")
    connection.close()


@pytest.mark.parametrize(
    ("recursive_triggers", "replace_succeeds"),
    [(False, True), (True, False)],
)
def test_delete_only_trigger_is_not_sufficient_for_replace(
    tmp_path: Path,
    recursive_triggers: bool,
    replace_succeeds: bool,
) -> None:
    connection = _connect(
        tmp_path / "delete-only.sqlite3",
        recursive_triggers=recursive_triggers,
    )
    connection.executescript(
        """
        CREATE TABLE delete_only_history (history_id TEXT PRIMARY KEY, value TEXT);
        CREATE TRIGGER delete_only_guard
        BEFORE DELETE ON delete_only_history
        BEGIN SELECT RAISE(ABORT, 'immutable'); END;
        """
    )
    connection.execute("INSERT INTO delete_only_history VALUES ('h1', 'original')")
    if replace_succeeds:
        connection.execute(
            "INSERT OR REPLACE INTO delete_only_history VALUES ('h1', 'replaced')"
        )
        assert (
            connection.execute(
                "SELECT value FROM delete_only_history WHERE history_id = 'h1'"
            ).fetchone()[0]
            == "replaced"
        )
    else:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT OR REPLACE INTO delete_only_history VALUES ('h1', 'replaced')"
            )
        assert (
            connection.execute(
                "SELECT value FROM delete_only_history WHERE history_id = 'h1'"
            ).fetchone()[0]
            == "original"
        )
    connection.close()


@pytest.mark.parametrize("recursive_triggers", [False, True])
def test_existing_measurement_insert_guard_blocks_replace(
    tmp_path: Path, recursive_triggers: bool
) -> None:
    connection = _connect(
        tmp_path / "measurement-replace.sqlite3",
        recursive_triggers=recursive_triggers,
    )
    _create_existing_schema(connection)
    _create_current_child_schema(connection)
    _, flock_id, daily_record_id = _create_legacy_fixture(connection)
    _insert_measurement(
        connection,
        observation_id="obs-stable",
        flock_id=flock_id,
        daily_record_id=daily_record_id,
        value=1.0,
    )
    _insert_measurement(
        connection,
        observation_id="obs-stable-successor",
        flock_id=flock_id,
        daily_record_id=daily_record_id,
        supersedes_id="obs-stable",
        value=2.0,
    )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT OR REPLACE INTO measurement_observations (
                observation_id, flock_id, daily_record_id, record_date,
                metric_name, value_numeric, unit, recorded_at, source_type,
                quality_status
            )
            VALUES (
                'obs-stable', ?, ?, '2026-12-01', 'feed_kg', 99.0, 'kg',
                '2026-12-02T12:00:00Z', 'manual_entry', 'observed'
            )
            """,
            (flock_id, daily_record_id),
        )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT OR REPLACE INTO measurement_observations (
                observation_id, flock_id, daily_record_id, record_date,
                metric_name, value_numeric, unit, recorded_at, source_type,
                quality_status, supersedes_observation_id, correction_reason
            )
            VALUES (
                'obs-other-successor', ?, ?, '2026-12-01', 'feed_kg', 3.0, 'kg',
                '2026-12-02T12:00:00Z', 'manual_entry', 'observed',
                'obs-stable', 'Replacement'
            )
            """,
            (flock_id, daily_record_id),
        )
    assert (
        connection.execute(
            "SELECT value_numeric FROM measurement_observations "
            "WHERE observation_id = 'obs-stable'"
        ).fetchone()[0]
        == 1.0
    )
    assert (
        connection.execute(
            "SELECT observation_id FROM measurement_observations "
            "WHERE supersedes_observation_id = 'obs-stable'"
        ).fetchone()[0]
        == "obs-stable-successor"
    )
    connection.close()


def test_population_revision_projection_event_trace_and_rollback(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    _, flock_id, daily_record_id = _create_legacy_fixture(connection)
    _create_population_tables(connection)

    with _transaction(connection):
        _insert_revision(
            connection,
            revision_id="rev-1",
            daily_record_id=daily_record_id,
            revision_number=1,
            mortality=4,
        )
        connection.execute(
            "INSERT INTO mortality_current VALUES (?, 'rev-1')",
            (daily_record_id,),
        )
        connection.execute(
            """
            INSERT INTO population_events (
                event_id, flock_id, event_kind, quantity,
                daily_record_id, revision_id
            )
            VALUES ('event-1', ?, 'mortality', 4, ?, 'rev-1')
            """,
            (flock_id, daily_record_id),
        )

    assert (
        connection.execute(
            "SELECT mortality FROM daily_records WHERE id = ?", (daily_record_id,)
        ).fetchone()[0]
        == 4
    )
    linked = connection.execute(
        """
        SELECT e.event_id, e.revision_id, r.daily_record_id
        FROM population_events e
        JOIN mortality_revisions r ON r.revision_id = e.revision_id
        WHERE e.event_id = 'event-1'
        """
    ).fetchone()
    assert tuple(linked) == ("event-1", "rev-1", daily_record_id)
    assert _population_balance(connection, flock_id) == 4
    assert (
        connection.execute(
            """
        SELECT count(*) FROM population_events
        WHERE daily_record_id = ? AND revision_id = 'rev-1'
        """,
            (daily_record_id,),
        ).fetchone()[0]
        == 1
    )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "UPDATE mortality_revisions SET reported_mortality = 9 "
            "WHERE revision_id = 'rev-1'"
        )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "UPDATE daily_records SET mortality = 9 WHERE id = ?",
            (daily_record_id,),
        )

    with pytest.raises(sqlite3.IntegrityError):
        with _transaction(connection):
            _insert_revision(
                connection,
                revision_id="rev-2",
                daily_record_id=daily_record_id,
                revision_number=2,
                mortality=2,
                predecessor="rev-1",
            )
            connection.execute(
                "UPDATE mortality_current SET revision_id = 'not-a-revision' "
                "WHERE daily_record_id = ?",
                (daily_record_id,),
            )
    assert (
        connection.execute(
            "SELECT revision_id FROM mortality_current WHERE daily_record_id = ?",
            (daily_record_id,),
        ).fetchone()[0]
        == "rev-1"
    )
    assert (
        connection.execute(
            "SELECT mortality FROM daily_records WHERE id = ?", (daily_record_id,)
        ).fetchone()[0]
        == 4
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM mortality_revisions WHERE revision_id = 'rev-2'"
        ).fetchone()[0]
        == 0
    )

    with pytest.raises(sqlite3.IntegrityError):
        _insert_revision(
            connection,
            revision_id="rev-missing",
            daily_record_id=daily_record_id,
            revision_number=2,
            mortality=None,
            status="missing",
            predecessor="rev-1",
        )
    assert (
        connection.execute(
            "SELECT mortality FROM daily_records WHERE id = ?", (daily_record_id,)
        ).fetchone()[0]
        == 4
    )


def test_mortality_correction_is_atomic_and_does_not_double_count_projection(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    _, flock_id, daily_record_id = _create_legacy_fixture(connection)
    _create_population_tables(connection)
    with _transaction(connection):
        _insert_revision(
            connection,
            revision_id="rev-1",
            daily_record_id=daily_record_id,
            revision_number=1,
            mortality=4,
        )
        connection.execute(
            "INSERT INTO mortality_current VALUES (?, 'rev-1')",
            (daily_record_id,),
        )
        connection.execute(
            """
            INSERT INTO population_events
                (event_id, flock_id, event_kind, quantity, daily_record_id, revision_id)
            VALUES ('event-1', ?, 'mortality', 4, ?, 'rev-1')
            """,
            (flock_id, daily_record_id),
        )

    with _transaction(connection):
        _insert_revision(
            connection,
            revision_id="rev-2",
            daily_record_id=daily_record_id,
            revision_number=2,
            mortality=2,
            predecessor="rev-1",
        )
        connection.execute(
            "UPDATE mortality_current SET revision_id = 'rev-2' "
            "WHERE daily_record_id = ?",
            (daily_record_id,),
        )
        connection.execute(
            """
            INSERT INTO population_events (
                event_id, flock_id, event_kind, quantity, reversal_of_event_id
            )
            VALUES ('reversal-1', ?, 'reversal', 4, 'event-1')
            """,
            (flock_id,),
        )
        connection.execute(
            """
            INSERT INTO population_events (
                event_id, flock_id, event_kind, quantity, daily_record_id, revision_id
            )
            VALUES ('event-2', ?, 'mortality', 2, ?, 'rev-2')
            """,
            (flock_id, daily_record_id),
        )

    projection = connection.execute(
        "SELECT mortality FROM daily_records WHERE id = ?", (daily_record_id,)
    ).fetchone()[0]
    assert projection == 2
    assert _population_balance(connection, flock_id) == 2
    assert _population_balance(connection, flock_id) != projection + 2
    assert (
        connection.execute(
            "SELECT revision_id FROM mortality_current WHERE daily_record_id = ?",
            (daily_record_id,),
        ).fetchone()[0]
        == "rev-2"
    )


def _insert_transfer(
    connection: sqlite3.Connection,
    transfer_id: str,
    source_flock: int,
    destination_flock: int,
    quantity: int = 3,
    effective_at: str = "2026-12-01T12:00:00Z",
) -> None:
    connection.execute(
        """
        INSERT INTO transfers (
            transfer_id, source_flock_id, destination_flock_id, quantity, effective_at
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (transfer_id, source_flock, destination_flock, quantity, effective_at),
    )


def _insert_transfer_leg(
    connection: sqlite3.Connection,
    *,
    event_id: str,
    transfer_id: str,
    kind: str,
    flock_id: int,
    counterparty: int,
    quantity: int = 3,
    effective_at: str = "2026-12-01T12:00:00Z",
) -> None:
    connection.execute(
        """
        INSERT INTO transfer_legs (
            event_id, transfer_id, event_kind, flock_id,
            counterparty_flock_id, quantity, effective_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            transfer_id,
            kind,
            flock_id,
            counterparty,
            quantity,
            effective_at,
        ),
    )


def test_transfer_posting_requires_two_matching_legs_and_rejects_duplicates(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    farm_id, source, _ = _create_legacy_fixture(connection)
    destination = connection.execute(
        """
        INSERT INTO flocks (farm_id, flock_name, species, initial_count)
        VALUES (?, 'Destination', 'Chicken', 20)
        """,
        (farm_id,),
    ).lastrowid
    _create_population_tables(connection)
    _insert_transfer(connection, "t-incomplete", source, destination)
    with pytest.raises(sqlite3.IntegrityError, match="exactly two matching legs"):
        connection.execute(
            "INSERT INTO transfer_postings VALUES ('t-incomplete', 'now')"
        )
    assert (
        connection.execute("SELECT count(*) FROM transfer_postings").fetchone()[0] == 0
    )

    _insert_transfer(connection, "t-valid", source, destination)
    _insert_transfer_leg(
        connection,
        event_id="out-1",
        transfer_id="t-valid",
        kind="transfer_out",
        flock_id=source,
        counterparty=destination,
    )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_transfer_leg(
            connection,
            event_id="out-duplicate",
            transfer_id="t-valid",
            kind="transfer_out",
            flock_id=source,
            counterparty=destination,
        )
    _insert_transfer_leg(
        connection,
        event_id="in-1",
        transfer_id="t-valid",
        kind="transfer_in",
        flock_id=destination,
        counterparty=source,
    )
    connection.execute("INSERT INTO transfer_postings VALUES ('t-valid', 'posted-at')")
    with pytest.raises(sqlite3.IntegrityError, match="legs are immutable"):
        _insert_transfer_leg(
            connection,
            event_id="late-leg",
            transfer_id="t-valid",
            kind="transfer_in",
            flock_id=destination,
            counterparty=source,
        )


def test_transfer_mismatch_and_failed_second_leg_roll_back_everything(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    farm_id, source, _ = _create_legacy_fixture(connection)
    destination = connection.execute(
        """
        INSERT INTO flocks (farm_id, flock_name, species, initial_count)
        VALUES (?, 'Destination', 'Chicken', 20)
        """,
        (farm_id,),
    ).lastrowid
    _create_population_tables(connection)

    _insert_transfer(connection, "t-mismatch", source, destination)
    _insert_transfer_leg(
        connection,
        event_id="bad-out",
        transfer_id="t-mismatch",
        kind="transfer_out",
        flock_id=source,
        counterparty=destination,
        quantity=2,
    )
    _insert_transfer_leg(
        connection,
        event_id="bad-in",
        transfer_id="t-mismatch",
        kind="transfer_in",
        flock_id=destination,
        counterparty=source,
        effective_at="2026-12-01T13:00:00Z",
    )
    with pytest.raises(sqlite3.IntegrityError, match="exactly two matching legs"):
        connection.execute(
            "INSERT INTO transfer_postings VALUES ('t-mismatch', 'posted-at')"
        )

    _insert_transfer(connection, "t-endpoint", source, destination)
    _insert_transfer_leg(
        connection,
        event_id="wrong-endpoint-out",
        transfer_id="t-endpoint",
        kind="transfer_out",
        flock_id=destination,
        counterparty=source,
    )
    _insert_transfer_leg(
        connection,
        event_id="right-endpoint-in",
        transfer_id="t-endpoint",
        kind="transfer_in",
        flock_id=destination,
        counterparty=source,
    )
    with pytest.raises(sqlite3.IntegrityError, match="exactly two matching legs"):
        connection.execute(
            "INSERT INTO transfer_postings VALUES ('t-endpoint', 'posted-at')"
        )

    with pytest.raises(sqlite3.IntegrityError):
        with _transaction(connection):
            _insert_transfer(connection, "t-rollback", source, destination)
            _insert_transfer_leg(
                connection,
                event_id="rollback-out",
                transfer_id="t-rollback",
                kind="transfer_out",
                flock_id=source,
                counterparty=destination,
            )
            _insert_transfer_leg(
                connection,
                event_id="rollback-in",
                transfer_id="t-rollback",
                kind="transfer_in",
                flock_id=destination,
                counterparty=source,
                quantity=99,
            )
            connection.execute(
                "INSERT INTO transfer_postings VALUES ('t-rollback', 'posted-at')"
            )
    assert (
        connection.execute(
            "SELECT count(*) FROM transfers WHERE transfer_id = 't-rollback'"
        ).fetchone()[0]
        == 0
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM transfer_legs WHERE transfer_id = 't-rollback'"
        ).fetchone()[0]
        == 0
    )


def test_transfer_correction_requires_both_reversals_and_rolls_back_atomically(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    farm_id, source, _ = _create_legacy_fixture(connection)
    destination = connection.execute(
        """
        INSERT INTO flocks (farm_id, flock_name, species, initial_count)
        VALUES (?, 'Destination', 'Chicken', 20)
        """,
        (farm_id,),
    ).lastrowid
    _create_population_tables(connection)
    _insert_transfer(connection, "t-correct", source, destination)
    _insert_transfer_leg(
        connection,
        event_id="corr-out",
        transfer_id="t-correct",
        kind="transfer_out",
        flock_id=source,
        counterparty=destination,
    )
    _insert_transfer_leg(
        connection,
        event_id="corr-in",
        transfer_id="t-correct",
        kind="transfer_in",
        flock_id=destination,
        counterparty=source,
    )
    connection.execute(
        "INSERT INTO transfer_postings VALUES ('t-correct', 'posted-at')"
    )

    with pytest.raises(sqlite3.IntegrityError, match="both exact reversals"):
        connection.execute(
            "INSERT INTO transfer_correction_postings "
            "VALUES ('correction-1', 't-correct')"
        )

    with pytest.raises(sqlite3.IntegrityError):
        with _transaction(connection):
            connection.execute(
                """
                INSERT INTO transfer_reversal_legs
                VALUES ('reverse-out', 'correction-2', 'corr-out', ?, 3, ?)
                """,
                (source, "2026-12-01T12:00:00Z"),
            )
            connection.execute(
                """
                INSERT INTO transfer_reversal_legs
                VALUES ('reverse-in', 'correction-2', 'corr-in', ?, 9, ?)
                """,
                (destination, "2026-12-01T12:00:00Z"),
            )
            connection.execute(
                """
                INSERT INTO transfer_correction_postings
                VALUES ('correction-2', 't-correct')
                """
            )
    assert (
        connection.execute(
            "SELECT count(*) FROM transfer_reversal_legs "
            "WHERE correction_id = 'correction-2'"
        ).fetchone()[0]
        == 0
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM transfer_correction_postings"
        ).fetchone()[0]
        == 0
    )


def test_chronological_calculation_is_insertion_order_independent_and_nonnegative() -> (
    None
):
    chronological = [
        ("2026-12-01T00:00:00Z", 8),
        ("2026-12-02T00:00:00Z", -3),
        ("2026-12-03T00:00:00Z", -2),
    ]
    assert (
        _validated_balance(chronological)
        == _validated_balance(list(reversed(chronological)))
        == 3
    )
    with pytest.raises(ValueError, match="negative"):
        _validated_balance(
            [
                ("2026-12-01T00:00:00Z", 2),
                ("2026-12-02T00:00:00Z", -3),
            ]
        )


def test_backdated_correction_revalidates_later_events() -> None:
    original = [
        ("2026-12-01T00:00:00Z", 5),
        ("2026-12-02T00:00:00Z", -4),
        ("2026-12-03T00:00:00Z", -1),
    ]
    assert _validated_balance(original) == 0
    corrected = [
        ("2026-12-01T00:00:00Z", 3),
        ("2026-12-02T00:00:00Z", -4),
        ("2026-12-03T00:00:00Z", -1),
    ]
    with pytest.raises(ValueError, match="negative"):
        _validated_balance(corrected)


def test_same_effective_time_is_explicitly_blocked_without_policy() -> None:
    with pytest.raises(UnresolvedEffectiveTie, match="not defined"):
        _validated_balance(
            [
                ("2026-12-01T00:00:00Z", 5),
                ("2026-12-01T00:00:00Z", -4),
            ]
        )


def test_farm_local_reporting_boundaries_and_effective_timezone_history() -> None:
    utc = ZoneInfo("UTC")
    new_york = ZoneInfo("America/New_York")
    spring_start, spring_end = _utc_bounds(date(2024, 3, 10), new_york)
    fall_start, fall_end = _utc_bounds(date(2024, 11, 3), new_york)
    assert spring_start == datetime(2024, 3, 10, 5, tzinfo=UTC)
    assert spring_end - spring_start == timedelta(hours=23)
    assert fall_start == datetime(2024, 11, 3, 4, tzinfo=UTC)
    assert fall_end - fall_start == timedelta(hours=25)

    timezone_history = [
        (datetime(2024, 1, 1, tzinfo=UTC), utc),
        (datetime(2024, 6, 1, tzinfo=UTC), new_york),
    ]

    def timezone_at(instant: datetime) -> ZoneInfo:
        applicable = [
            item for item in timezone_history if item[0] <= instant.astimezone(UTC)
        ]
        if not applicable:
            raise ValueError("no explicitly configured timezone effective")
        return max(applicable, key=lambda item: item[0])[1]

    with pytest.raises(ValueError, match="no explicitly configured"):
        timezone_at(datetime(2023, 12, 31, tzinfo=UTC))
    assert timezone_at(datetime(2024, 5, 1, tzinfo=UTC)).key == "UTC"
    assert timezone_at(datetime(2024, 7, 1, tzinfo=UTC)).key == "America/New_York"


def test_ambiguous_and_nonexistent_local_times_are_rejected() -> None:
    timezone = ZoneInfo("America/New_York")
    with pytest.raises(ValueError, match="ambiguous"):
        _resolve_local_wall_time(datetime(2024, 11, 3, 1, 30), timezone)
    with pytest.raises(ValueError, match="nonexistent"):
        _resolve_local_wall_time(datetime(2024, 3, 10, 2, 30), timezone)
    assert _resolve_local_wall_time(
        datetime(2024, 3, 10, 3, 30), timezone
    ).utcoffset() == timedelta(hours=-4)


def _schema_snapshot(connection: sqlite3.Connection) -> dict[tuple[str, str], str]:
    return {
        (row["type"], row["name"]): row["sql"] or ""
        for row in connection.execute(
            """
            SELECT type, name, sql FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
            ORDER BY type, name
            """
        )
    }


def _normalise_schema_sql(value: str) -> str:
    return "".join(value.lower().split()).replace("ifnotexists", "")


def _seed_rebuild_fixture(
    connection: sqlite3.Connection,
) -> tuple[tuple[int, ...], dict]:
    farm_id, flock_id, first_record_id = _create_legacy_fixture(connection)
    duplicate_record_id = connection.execute(
        """
        INSERT INTO daily_records (flock_id, record_date, mortality, notes)
        VALUES (?, '2026-12-01', 5, 'historical duplicate')
        """,
        (flock_id,),
    ).lastrowid
    second_record_id = connection.execute(
        """
        INSERT INTO daily_records (flock_id, record_date, mortality, notes)
        VALUES (?, '2026-12-02', 7, 'preserve')
        """,
        (flock_id,),
    ).lastrowid
    deleted_id = connection.execute(
        """
        INSERT INTO daily_records (flock_id, record_date, mortality)
        VALUES (?, '2026-12-03', 1)
        """,
        (flock_id,),
    ).lastrowid
    connection.execute("DELETE FROM daily_records WHERE id = ?", (deleted_id,))

    _insert_measurement(
        connection,
        observation_id="rebuild-observation",
        flock_id=flock_id,
        daily_record_id=second_record_id,
    )
    connection.execute(
        """
        INSERT INTO measurement_correction_requests (
            request_id, target_observation_id, proposed_value_numeric,
            correction_reason, requested_at
        )
        VALUES ('rebuild-request', 'rebuild-observation', 2.0,
                'Correction', '2026-12-03T12:00:00Z')
        """
    )
    _insert_measurement(
        connection,
        observation_id="rebuild-observation-correction",
        flock_id=flock_id,
        daily_record_id=second_record_id,
        supersedes_id="rebuild-observation",
        value=2.0,
    )
    connection.execute(
        """
        INSERT INTO measurement_correction_request_events (
            event_id, request_id, outcome, outcome_reason, event_at,
            created_observation_id
        )
        VALUES ('rebuild-event', 'rebuild-request', 'approved', 'Reviewed',
                '2026-12-03T13:00:00Z', 'rebuild-observation-correction')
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
            'rebuild-pending-review', ?, ?, '2026-12-02', 'feed_kg', 3.0, 'kg',
            '2026-12-02T12:00:00Z', 'manual_entry', 'pending_validation'
        )
        """,
        (flock_id, second_record_id),
    )
    connection.execute(
        """
        INSERT INTO measurement_quality_review_events (
            event_id, observation_id, decision, review_reason, reviewed_at
        )
        VALUES ('rebuild-review', 'rebuild-pending-review',
                'accepted', 'Reviewed', '2026-12-03T14:00:00Z')
        """
    )
    connection.commit()
    rows = [
        tuple(row)
        for row in connection.execute(
            """
            SELECT id, flock_id, record_date, feed_kg, water_litres, mortality,
                   average_weight_kg, temperature_c, humidity_percent, notes, created_at
            FROM daily_records ORDER BY id
            """
        )
    ]
    return (first_record_id, duplicate_record_id, second_record_id), {
        "farm_id": farm_id,
        "flock_id": flock_id,
        "rows": rows,
        "daily_column_info": [
            tuple(row) for row in connection.execute("PRAGMA table_info(daily_records)")
        ],
        "daily_foreign_keys": [
            tuple(row)
            for row in connection.execute("PRAGMA foreign_key_list(daily_records)")
        ],
        "schema": _schema_snapshot(connection),
        "sequence": connection.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'daily_records'"
        ).fetchone()[0],
        "observations": connection.execute(
            "SELECT count(*) FROM measurement_observations"
        ).fetchone()[0],
        "correction_requests": connection.execute(
            "SELECT count(*) FROM measurement_correction_requests"
        ).fetchone()[0],
        "correction_events": connection.execute(
            "SELECT count(*) FROM measurement_correction_request_events"
        ).fetchone()[0],
        "quality_events": connection.execute(
            "SELECT count(*) FROM measurement_quality_review_events"
        ).fetchone()[0],
    }


def test_nullable_rebuild_preserves_rows_children_schema_and_sequence(
    tmp_path: Path,
) -> None:
    connection = _connect(tmp_path / "nullable-rebuild.sqlite3")
    _create_existing_schema(connection)
    _create_current_child_schema(connection)
    record_ids, before = _seed_rebuild_fixture(connection)

    _rebuild_daily_records_nullable(connection)

    after_rows = [
        tuple(row)
        for row in connection.execute(
            """
            SELECT id, flock_id, record_date, feed_kg, water_litres, mortality,
                   average_weight_kg, temperature_c, humidity_percent, notes, created_at
            FROM daily_records ORDER BY id
            """
        )
    ]
    assert after_rows == before["rows"]
    assert tuple(row[0] for row in after_rows) == record_ids
    assert [row[5] for row in after_rows] == [0, 5, 7]
    columns = {
        row["name"]: row
        for row in connection.execute("PRAGMA table_info(daily_records)")
    }
    assert columns["mortality"]["notnull"] == 0
    assert columns["mortality"]["dflt_value"] is None
    actual_column_info = [
        tuple(row) for row in connection.execute("PRAGMA table_info(daily_records)")
    ]
    for before_column, after_column in zip(
        before["daily_column_info"], actual_column_info, strict=True
    ):
        if before_column[1] == "mortality":
            assert after_column[0:3] == before_column[0:3]
            assert after_column[5] == before_column[5]
        else:
            assert after_column == before_column
    assert [
        tuple(row)
        for row in connection.execute("PRAGMA foreign_key_list(daily_records)")
    ] == before["daily_foreign_keys"]
    assert "uq_daily_records_id_flock" in {
        row["name"] for row in connection.execute("PRAGMA index_list(daily_records)")
    }
    assert {
        (row["table"], row["from"], row["to"], row["on_delete"])
        for row in connection.execute(
            "PRAGMA foreign_key_list(measurement_observations)"
        )
    } >= {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        ("daily_records", "flock_id", "flock_id", "RESTRICT"),
    }
    after_schema = _schema_snapshot(connection)
    for key, definition in before["schema"].items():
        if key == ("table", "daily_records"):
            continue
        if key == ("index", "uq_daily_records_id_flock"):
            assert _normalise_schema_sql(after_schema[key]) == _normalise_schema_sql(
                definition
            )
        else:
            assert after_schema[key] == definition
    assert (
        connection.execute("SELECT count(*) FROM measurement_observations").fetchone()[
            0
        ]
        == before["observations"]
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM measurement_correction_requests"
        ).fetchone()[0]
        == before["correction_requests"]
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM measurement_correction_request_events"
        ).fetchone()[0]
        == before["correction_events"]
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM measurement_quality_review_events"
        ).fetchone()[0]
        == before["quality_events"]
    )
    assert (
        connection.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'daily_records'"
        ).fetchone()[0]
        == before["sequence"]
    )
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO daily_records (flock_id, record_date, mortality)
            VALUES (?, '2026-12-05', -1)
            """,
            (before["flock_id"],),
        )
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            """
            INSERT INTO daily_records (
                flock_id, record_date, mortality, humidity_percent
            )
            VALUES (?, '2026-12-05', 0, 101)
            """,
            (before["flock_id"],),
        )
    next_id = connection.execute(
        """
        INSERT INTO daily_records (flock_id, record_date, mortality)
        VALUES (?, '2026-12-04', NULL)
        """,
        (before["flock_id"],),
    ).lastrowid
    assert next_id > before["sequence"]
    connection.close()


def test_nullable_rebuild_failure_rolls_back_before_restoring_foreign_keys(
    tmp_path: Path,
) -> None:
    connection = _connect(tmp_path / "nullable-rebuild-rollback.sqlite3")
    _create_existing_schema(connection)
    _create_current_child_schema(connection)
    _, before = _seed_rebuild_fixture(connection)
    before_schema = _schema_snapshot(connection)

    with pytest.raises(RuntimeError, match="injected rebuild failure"):
        _rebuild_daily_records_nullable(connection, inject_failure=True)

    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert _schema_snapshot(connection) == before_schema
    rows = [
        tuple(row)
        for row in connection.execute(
            """
            SELECT id, flock_id, record_date, feed_kg, water_litres, mortality,
                   average_weight_kg, temperature_c, humidity_percent, notes, created_at
            FROM daily_records ORDER BY id
            """
        )
    ]
    assert rows == before["rows"]
    assert (
        connection.execute("SELECT count(*) FROM measurement_observations").fetchone()[
            0
        ]
        == before["observations"]
    )
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    connection.close()


def test_nullable_rebuild_supports_empty_initialized_database(
    tmp_path: Path,
) -> None:
    connection = _connect(tmp_path / "nullable-rebuild-empty.sqlite3")
    _create_existing_schema(connection)
    _create_current_child_schema(connection)
    connection.execute("PRAGMA foreign_keys = ON")

    _rebuild_daily_records_nullable(connection)

    mortality_column = next(
        row
        for row in connection.execute("PRAGMA table_info(daily_records)")
        if row["name"] == "mortality"
    )
    assert mortality_column["notnull"] == 0
    assert mortality_column["dflt_value"] is None
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert connection.execute("SELECT count(*) FROM daily_records").fetchone()[0] == 0
    connection.close()


def test_runner_style_deferred_fk_rebuild_fails_at_commit_and_rolls_back(
    isolated_connection: sqlite3.Connection,
) -> None:
    connection = isolated_connection
    _, flock_id, daily_record_id = _create_legacy_fixture(connection)
    _insert_measurement(
        connection,
        observation_id="restrictive-child",
        flock_id=flock_id,
        daily_record_id=daily_record_id,
    )
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        with _transaction(connection):
            _rebuild_daily_records_deferred_fk(connection)
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA defer_foreign_keys").fetchone()[0] == 0
    assert (
        connection.execute(
            "SELECT mortality FROM daily_records WHERE id = ?", (daily_record_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        connection.execute(
            "SELECT count(*) FROM measurement_observations "
            "WHERE observation_id = 'restrictive-child'"
        ).fetchone()[0]
        == 1
    )
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
