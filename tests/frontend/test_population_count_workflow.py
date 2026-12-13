"""Disposable UI tests for the observed-count workflow.

Manual accessibility checks remain necessary: use keyboard-only navigation,
confirm announcements with a screen reader, and inspect narrow/mobile layout.
"""

from __future__ import annotations

import pytest
from app.database import connection as database_connection
from app.database.migrations.runner import migrate
from app.frontend import population_views
from app.services.analytics_service import AnalyticsService
from app.services.farm_service import FarmService
from app.services.population_application_service import PopulationApplicationService
from streamlit.testing.v1 import AppTest

_UNSET = object()


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    database_path = tmp_path / "observed-count-workflow.sqlite3"
    monkeypatch.setattr(database_connection, "DATA_DIR", tmp_path)
    monkeypatch.setattr(database_connection, "DATABASE_PATH", database_path)
    database_connection.initialise_database()
    with database_connection.get_connection() as connection:
        migrate(connection)
        farm_id = connection.execute(
            "INSERT INTO farms (farm_name, farmer_name) VALUES ('Farm', 'Owner')"
        ).lastrowid
        flock_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Flock', 'Chicken', 100)""",
            (farm_id,),
        ).lastrowid
        sibling_flock_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Sibling flock', 'Chicken', 25)""",
            (farm_id,),
        ).lastrowid
        other_farm_id = connection.execute(
            "INSERT INTO farms (farm_name, farmer_name) VALUES ('Other farm', 'Owner')"
        ).lastrowid
        other_flock_id = connection.execute(
            """INSERT INTO flocks (farm_id, flock_name, species, initial_count)
               VALUES (?, 'Other flock', 'Chicken', 50)""",
            (other_farm_id,),
        ).lastrowid
        daily_record_id = connection.execute(
            """INSERT INTO daily_records (flock_id, record_date, mortality)
               VALUES (?, '2026-03-04', 3)""",
            (flock_id,),
        ).lastrowid
        connection.execute(
            """INSERT INTO farm_reporting_timezone_history (
                   timezone_setting_id, farm_id, timezone_name,
                   effective_from_utc, recorded_at_utc, source_type,
                   actor_attribution
               ) VALUES ('workflow-tz', ?, 'America/Los_Angeles', ?, ?,
                         'manual_entry', 'self_reported')""",
            (
                farm_id,
                "2020-01-01T00:00:00.000000Z",
                "2020-01-01T00:00:00.000000Z",
            ),
        )
    return {
        "farm_id": farm_id,
        "flock_id": flock_id,
        "sibling_flock_id": sibling_flock_id,
        "other_farm_id": other_farm_id,
        "other_flock_id": other_flock_id,
        "daily_record_id": daily_record_id,
        "database_path": database_path,
        "service": PopulationApplicationService(),
        "farm_service": FarmService(),
    }


def _app(workflow, *, farm_id=_UNSET, flock_id=_UNSET):
    return AppTest.from_function(
        _observed_count_test_script,
        kwargs={
            "service": workflow["service"],
            "farm_id": workflow["farm_id"] if farm_id is _UNSET else farm_id,
            "flock_id": workflow["flock_id"] if flock_id is _UNSET else flock_id,
            "farm_service": workflow["farm_service"],
        },
    ).run()


def _observed_count_test_script(service, farm_id, flock_id, farm_service):
    """Named, self-contained function serialized by Streamlit AppTest."""
    from app.frontend.population_views import render_observed_counts

    render_observed_counts(
        service,
        farm_id=farm_id,
        flock_id=flock_id,
        farm_service=farm_service,
    )


def _capture_table_rows(monkeypatch):
    captured = []

    def capture(rows):
        captured.extend(rows)

    monkeypatch.setattr(population_views, "render_data_table", capture)
    return captured


def _fill_form(
    app,
    *,
    date="2026-03-04",
    time="09:30",
    count="84",
    method="Visual house count",
    source_reference="",
    limitations="",
    notes="",
):
    app.text_input(key="observed_count_date").set_value(date)
    app.text_input(key="observed_count_time").set_value(time)
    app.text_input(key="observed_count_quantity").set_value(count)
    app.text_input(key="observed_count_method").set_value(method)
    app.text_input(key="observed_count_source_reference").set_value(source_reference)
    app.text_area(key="observed_count_limitations").set_value(limitations)
    app.text_area(key="observed_count_notes").set_value(notes)
    app.form_submit_button(key="save_observed_count").click()
    return app.run()


def test_workflow_requires_farm_flock_and_timezone(workflow):
    no_farm = _app(workflow, farm_id=None, flock_id=None)
    assert any("Select a farm" in item.value for item in no_farm.markdown)

    no_flock = _app(workflow, flock_id=None)
    assert any("Select a flock" in item.value for item in no_flock.markdown)

    outside_farm = _app(
        workflow,
        flock_id=workflow["other_flock_id"],
    )
    assert any("does not belong" in item.value for item in outside_farm.error)

    unconfigured = _app(
        workflow,
        farm_id=workflow["other_farm_id"],
        flock_id=workflow["other_flock_id"],
    )
    assert any("timezone" in item.value for item in unconfigured.warning)
    assert unconfigured.form_submit_button(key="save_observed_count").disabled

    with database_connection.get_connection() as connection:
        connection.execute(
            """INSERT INTO farm_reporting_timezone_history (
                   timezone_setting_id, farm_id, timezone_name,
                   effective_from_utc, recorded_at_utc, source_type,
                   actor_attribution
               ) VALUES ('invalid-tz', ?, 'Not/A_Real_Zone', ?, ?,
                         'manual_entry', 'self_reported')""",
            (
                workflow["other_farm_id"],
                "2020-01-01T00:00:00.000000Z",
                "2020-01-01T00:00:00.000000Z",
            ),
        )
    invalid_timezone = _app(
        workflow,
        farm_id=workflow["other_farm_id"],
        flock_id=workflow["other_flock_id"],
    )
    assert any("invalid" in item.value for item in invalid_timezone.warning)
    assert invalid_timezone.form_submit_button(key="save_observed_count").disabled


def test_empty_history_has_clear_state(workflow):
    app = _app(workflow)
    assert any("No observations yet" in item.value for item in app.markdown)


def test_valid_observation_and_explicit_zero_are_saved_with_provenance(
    workflow, monkeypatch
):
    rendered_rows = _capture_table_rows(monkeypatch)
    analytics = AnalyticsService()
    before = analytics.get_flock_summary(workflow["flock_id"])
    app = _app(workflow)
    _fill_form(
        app,
        count="0",
        source_reference="house log 12",
        limitations="rear pen not visible",
        notes="Counted before feeding",
    )
    assert any("Observed count saved" in item.value for item in app.success)
    assert len(rendered_rows) == 1
    assert rendered_rows[0]["Count"] == "0"
    assert rendered_rows[0]["Method"] == "Visual house count"
    assert "house log 12" in rendered_rows[0]["Source"]
    assert rendered_rows[0]["Limitations"] == "rear pen not visible"
    assert rendered_rows[0]["Notes"] == "Counted before feeding"

    with database_connection.get_connection() as connection:
        rows = connection.execute(
            """SELECT count, status, method, reporting_date, reporting_timezone,
                      observed_at, recorded_at, source_reference, notes,
                      coverage_limitations
               FROM population_count_observations"""
        ).fetchall()
        assert len(rows) == 1
        row = rows[0]
        assert row["count"] == 0
        assert row["status"] == "observed"
        assert row["method"] == "Visual house count"
        assert row["source_reference"] == "house log 12"
        assert row["notes"] == "Counted before feeding"
        assert row["coverage_limitations"] == '["rear pen not visible"]'
        assert row["reporting_date"] == "2026-03-04"
        assert row["reporting_timezone"] == "America/Los_Angeles"
        assert row["observed_at"] == "2026-03-04T17:30:00.000000Z"
        assert row["recorded_at"].endswith("Z")
        assert (
            connection.execute("SELECT COUNT(*) FROM population_events").fetchone()[0]
            == 0
        )
    assert analytics.get_flock_summary(workflow["flock_id"]) == before


@pytest.mark.parametrize(
    ("date", "time", "count", "method"),
    [
        ("bad-date", "09:30", "1", "Method"),
        ("2026-03-04", "bad-time", "1", "Method"),
        ("2026-03-04", "09:30", "-1", "Method"),
        ("2026-03-04", "09:30", "2.5", "Method"),
        ("2026-03-04", "09:30", "1", ""),
        ("2026-03-08", "02:30", "1", "Method"),
        ("2026-11-01", "01:30", "1", "Method"),
    ],
)
def test_invalid_inputs_and_dst_times_are_rejected(workflow, date, time, count, method):
    app = _app(workflow)
    app.text_input(key="observed_count_date").set_value(date)
    app.text_input(key="observed_count_time").set_value(time)
    app.text_input(key="observed_count_quantity").set_value(count)
    app.text_input(key="observed_count_method").set_value(method)
    app.form_submit_button(key="save_observed_count").click()
    app.run()
    assert app.error
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_count_observations"
            ).fetchone()[0]
            == 0
        )


def test_history_is_flock_scoped_and_null_is_distinct_from_zero(workflow):
    with database_connection.get_connection() as connection:
        connection.execute(
            """INSERT INTO population_count_observations (
                   observation_id, flock_id, status, count, observed_at, recorded_at,
                   source_type, method, reporting_date, reporting_timezone,
                   coverage_limitations, actor_attribution
               ) VALUES ('zero-observation', ?, 'observed', 0, ?, ?,
                         'manual_entry', 'visual', '2026-03-04',
                         'America/Los_Angeles', '[]', 'self_reported')""",
            (
                workflow["flock_id"],
                "2026-03-04T18:00:00.000000Z",
                "2026-03-04T18:01:00.000000Z",
            ),
        )
        connection.execute(
            """INSERT INTO population_count_observations (
                   observation_id, flock_id, status, count, observed_at, recorded_at,
                   source_type, method, reporting_date, reporting_timezone,
                   coverage_limitations, actor_attribution
               ) VALUES ('null-observation', ?, 'unavailable', NULL, NULL, ?,
                         'manual_entry', 'not reported', NULL, NULL, '[]',
                         'self_reported')""",
            (workflow["flock_id"], "2026-03-04T18:00:00.000000Z"),
        )
        connection.execute(
            """INSERT INTO population_count_observations (
                   observation_id, flock_id, status, count, observed_at, recorded_at,
                   source_type, method, reporting_date, reporting_timezone,
                   coverage_limitations, actor_attribution
               ) VALUES ('other-flock-observation', ?, 'observed', 7, ?, ?,
                         'manual_entry', 'visual', '2026-03-04',
                         'America/Los_Angeles', '[]',
                         'self_reported')""",
            (
                workflow["sibling_flock_id"],
                "2026-03-04T18:00:00.000000Z",
                "2026-03-04T18:01:00.000000Z",
            ),
        )
    history = workflow["service"].get_count_observation_history(workflow["flock_id"])
    formatted = population_views._history_rows(history)
    assert {item["observation_id"] for item in history} == {
        "null-observation",
        "zero-observation",
    }
    by_id = {item["Observation ID"]: item for item in formatted}
    assert by_id["zero-observation"]["Count"] == "0"
    assert by_id["null-observation"]["Count"] == "Not recorded"
    assert by_id["null-observation"]["Status"] == "Unavailable"
    assert {item["Count"] for item in formatted} == {"0", "Not recorded"}


def test_failed_save_retains_retry_identity_and_does_not_change_legacy_data(
    workflow, monkeypatch
):
    _capture_table_rows(monkeypatch)
    with database_connection.get_connection() as connection:
        connection.execute(
            """CREATE TRIGGER fail_observed_count AFTER INSERT ON
               population_count_observations BEGIN
                 SELECT RAISE(ABORT, 'injected write failure');
               END"""
        )
    service = workflow["service"]
    original = service.record_count_observation
    attempts = []

    def capture_command(observation):
        attempts.append(observation)
        return original(observation)

    monkeypatch.setattr(service, "record_count_observation", capture_command)
    app = _app(workflow)
    _fill_form(app)
    assert any("injected write failure" in item.value for item in app.error)
    assert not app.success
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_count_observations"
            ).fetchone()[0]
            == 0
        )
        connection.execute("DROP TRIGGER fail_observed_count")

    # The same form payload, stable ID and timestamp are retried after rollback.
    app.form_submit_button(key="save_observed_count").click()
    app.run()
    assert app.success
    assert len(attempts) == 2
    assert attempts[0].observation_id == attempts[1].observation_id
    assert attempts[0].recorded_at == attempts[1].recorded_at
    assert attempts[0].count == attempts[1].count == 84
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM population_count_observations"
            ).fetchone()[0]
            == 1
        )
        assert (
            connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?",
                (workflow["daily_record_id"],),
            ).fetchone()[0]
            == 3
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM population_events").fetchone()[0]
            == 0
        )


def test_changed_retry_payload_uses_fresh_identity(workflow, monkeypatch):
    _capture_table_rows(monkeypatch)
    app = _app(workflow)
    _fill_form(app, count="84")
    first_id = workflow["service"].get_count_observation_history(workflow["flock_id"])[
        0
    ]["observation_id"]
    app.text_input(key="observed_count_quantity").set_value("85")
    app.form_submit_button(key="save_observed_count").click()
    app.run()
    history = workflow["service"].get_count_observation_history(workflow["flock_id"])
    assert len(history) == 2
    assert {item["count"] for item in history} == {84, 85}
    assert len({item["observation_id"] for item in history}) == 2
    assert first_id in {item["observation_id"] for item in history}


def test_missing_population_schema_is_reported_without_migration(workflow):
    with database_connection.get_connection() as connection:
        connection.execute("DROP TABLE population_count_observations")
    app = _app(workflow)
    assert any("storage is unavailable" in item.value for item in app.warning)
    assert not app.success
    with database_connection.get_connection() as connection:
        assert (
            connection.execute(
                """SELECT COUNT(*) FROM sqlite_master
               WHERE type = 'table' AND name = 'population_count_observations'"""
            ).fetchone()[0]
            == 0
        )
