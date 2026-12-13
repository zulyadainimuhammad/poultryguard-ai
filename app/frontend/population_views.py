"""Presentation for the observed-count workflow.

Manual accessibility checks: complete the form with keyboard only, confirm
focus order and error announcements with a screen reader, and inspect both
desktop and narrow/mobile layouts.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st
from app.database import PopulationCountObservation, PopulationObservationStatus
from app.frontend.ui_components import (
    render_data_table,
    render_empty_state,
    render_feedback,
    render_section_header,
)
from app.services.farm_service import FarmService
from app.services.population_application_service import PopulationApplicationService


def _parse_local_datetime(local_date: str, local_time: str) -> datetime:
    try:
        parsed_date = date.fromisoformat(local_date.strip())
        parsed_time = time.fromisoformat(local_time.strip())
    except ValueError as exc:
        raise ValueError(
            "Enter a valid observed date (YYYY-MM-DD) and time (HH:MM)."
        ) from exc
    if parsed_time.tzinfo is not None or parsed_time.second or parsed_time.microsecond:
        raise ValueError("Enter the local observation time as HH:MM.")
    return datetime.combine(parsed_date, parsed_time)


def _retry_identity(flock_id: int, payload: dict[str, Any]) -> tuple[str, datetime]:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    key = f"observed_count_retry_{flock_id}"
    saved = st.session_state.get(key)
    if saved is None or saved["payload_hash"] != digest:
        saved = {
            "payload_hash": digest,
            "observation_id": str(uuid.uuid4()),
            "recorded_at": datetime.now(UTC),
        }
        st.session_state[key] = saved
    return saved["observation_id"], saved["recorded_at"]


def _history_rows(history: list[dict[str, Any]]) -> list[dict[str, str]]:
    display: list[dict[str, str]] = []
    for item in history:
        observed_at = item["observed_at"]
        local_display = "Not recorded"
        if observed_at is not None:
            instant = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
            timezone_name = item["reporting_timezone"]
            if timezone_name:
                try:
                    local_display = instant.astimezone(
                        ZoneInfo(timezone_name)
                    ).isoformat(timespec="minutes")
                except (ZoneInfoNotFoundError, ValueError):
                    local_display = f"{observed_at} UTC"
            else:
                local_display = f"{observed_at} UTC"
        recorded_at = datetime.fromisoformat(
            item["recorded_at"].replace("Z", "+00:00")
        ).astimezone(UTC)
        display.append(
            {
                "Observed date/time": local_display,
                "Count": "Not recorded"
                if item["count"] is None
                else str(item["count"]),
                "Status": str(item["status"]).replace("_", " ").title(),
                "Method": item["method"],
                "Source": (
                    f"{item['source_type']} · {item['source_reference']}"
                    if item["source_reference"]
                    else item["source_type"]
                ),
                "Limitations": "; ".join(json.loads(item["coverage_limitations"])),
                "Notes": item["notes"] or "",
                "Recorded at (UTC)": recorded_at.isoformat(timespec="seconds"),
                "Observation ID": item["observation_id"],
            }
        )
    return display


def render_observed_counts(
    service: PopulationApplicationService,
    *,
    farm_id: int | None,
    flock_id: int | None,
    farm_service: FarmService,
) -> None:
    """Render observation entry and history for the selected farm and flock."""
    render_section_header(
        "Observed bird counts",
        "Record a directly observed count. This record is not a calculated population.",
    )
    if farm_id is None:
        render_empty_state(
            "Select a farm",
            "Choose or register a farm using the existing farm controls.",
        )
        return
    if flock_id is None:
        render_empty_state(
            "Select a flock", "Choose or register a flock for the active farm."
        )
        return
    flock = farm_service.get_flock(flock_id)
    if flock is None or flock["farm_id"] != farm_id:
        render_feedback(
            "error", "The selected flock does not belong to the active farm."
        )
        return

    try:
        settings = service.get_farm_reporting_timezone_history(farm_id)
    except (sqlite3.Error, ValueError) as exc:
        render_feedback(
            "warning",
            "Observed-count storage is unavailable. The required population schema "
            "is not ready; ask an administrator to configure it. No migration was run.",
        )
        st.caption(str(exc))
        return

    timezone_error = None
    if not settings:
        timezone_error = "no effective reporting timezone is configured"
    else:
        try:
            for setting in settings:
                ZoneInfo(setting["timezone_name"])
                effective_from = datetime.fromisoformat(
                    setting["effective_from_utc"].replace("Z", "+00:00")
                )
                if effective_from.tzinfo is None or effective_from.utcoffset() is None:
                    raise ValueError("effective time has no UTC offset")
        except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
            timezone_error = f"the farm timezone history is invalid ({exc})"
    timezone_ready = timezone_error is None
    if not timezone_ready:
        render_feedback(
            "warning",
            "Recording is disabled because " + str(timezone_error) + ".",
        )

    st.markdown("**Record an observation**")
    with st.form("observed_count_form", clear_on_submit=False):
        observed_date = st.text_input(
            "Observed local date (YYYY-MM-DD)", key="observed_count_date"
        )
        observed_time = st.text_input(
            "Observed local time (HH:MM, 24-hour)", key="observed_count_time"
        )
        count_text = st.text_input(
            "Birds counted",
            key="observed_count_quantity",
            help="Zero is a valid observed count.",
        )
        method = st.text_input(
            "Counting method", key="observed_count_method", max_chars=120
        )
        source_reference = st.text_input(
            "Source reference (optional)", key="observed_count_source_reference"
        )
        limitations_text = st.text_area(
            "Coverage limitations (optional; one per line)",
            key="observed_count_limitations",
        )
        notes = st.text_area("Notes (optional)", key="observed_count_notes")
        submitted = st.form_submit_button(
            "Save observed count",
            type="primary",
            disabled=not timezone_ready,
            key="save_observed_count",
        )

    if submitted:
        try:
            local_datetime = _parse_local_datetime(observed_date, observed_time)
            if not re.fullmatch(r"[0-9]+", count_text.strip()):
                raise ValueError("Bird count must be a whole number of zero or more.")
            count_value = int(count_text.strip())
            if not method.strip():
                raise ValueError("Enter the counting method.")
            observed_at, reporting_date, timezone_name = (
                service.resolve_local_observation_time(farm_id, local_datetime)
            )
            payload = {
                "flock_id": flock_id,
                "status": PopulationObservationStatus.OBSERVED.value,
                "count": count_value,
                "observed_at": observed_at.isoformat(),
                "reporting_date": reporting_date.isoformat(),
                "reporting_timezone": timezone_name,
                "source_type": "manual_entry",
                "method": method.strip(),
                "source_reference": source_reference.strip() or None,
                "coverage_limitations": [
                    line.strip()
                    for line in limitations_text.splitlines()
                    if line.strip()
                ],
                "notes": notes.strip() or None,
            }
            observation_id, recorded_at = _retry_identity(flock_id, payload)
            observation = PopulationCountObservation(
                observation_id=observation_id,
                flock_id=flock_id,
                status=PopulationObservationStatus.OBSERVED,
                count=count_value,
                observed_at=observed_at,
                recorded_at=recorded_at,
                source_type="manual_entry",
                method=method.strip(),
                reporting_date=reporting_date,
                reporting_timezone=timezone_name,
                source_reference=source_reference.strip() or None,
                coverage_limitations=tuple(payload["coverage_limitations"]),
                notes=notes.strip() or None,
            )
            service.record_count_observation(observation)
            render_feedback(
                "success",
                f"Observed count saved. Record ID: {observation_id}. Recorded at "
                f"{recorded_at.isoformat(timespec='seconds')} (UTC).",
            )
        except Exception as exc:
            render_feedback("error", str(exc))

    st.markdown("**Observation history**")
    try:
        history = service.get_count_observation_history(flock_id)
    except (sqlite3.Error, ValueError) as exc:
        render_feedback(
            "warning",
            "Observed-count storage is unavailable. Observation history could not "
            "be loaded.",
        )
        st.caption(str(exc))
        return
    if not history:
        render_empty_state(
            "No observations yet", "Saved bird-count observations will appear here."
        )
    else:
        render_data_table(_history_rows(history))
