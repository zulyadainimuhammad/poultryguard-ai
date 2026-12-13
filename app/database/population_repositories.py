"""Repositories for the dormant population persistence foundation.

All writes use the injected Unit-of-Work connection. Repository methods never
commit or close that connection; multi-row commands use savepoints so a caller
may catch a failed command without retaining its partial writes.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any

from .models import (
    DailyRecordMortalityRevision,
    PopulationCountObservation,
    PopulationEvent,
    PopulationEventKind,
    PopulationOpeningBasis,
    PopulationReportingPrecision,
)
from .population_policy import (
    POLICY_DEFINITION_HASH,
    POLICY_DEFINITION_JSON,
    POLICY_VERSION,
    canonical_membership_manifest,
)


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Population persistence requires timezone-aware times.")
    return (
        value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    )


def _date(value: date | str | None) -> str | None:
    return value.isoformat() if isinstance(value, date) else value


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


class _PopulationRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    @contextmanager
    def _command(self) -> Iterator[None]:
        name = f"population_{uuid.uuid4().hex}"
        self.connection.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            self.connection.execute(f"ROLLBACK TO {name}")
            self.connection.execute(f"RELEASE {name}")
            raise
        else:
            self.connection.execute(f"RELEASE {name}")

    def _daily_mortality(self, daily_record_id: int) -> int:
        row = self.connection.execute(
            "SELECT mortality FROM daily_records WHERE id = ?", (daily_record_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Daily record does not exist.")
        return row["mortality"]

    def _assert_intent_consumed(self, intent_id: str) -> None:
        row = self.connection.execute(
            "SELECT status FROM population_projection_write_intents "
            "WHERE intent_id = ?",
            (intent_id,),
        ).fetchone()
        if row is None or row["status"] != "consumed":
            raise ValueError("Projection intent was not consumed exactly once.")
        active = self.connection.execute(
            "SELECT 1 FROM population_projection_write_intent_current "
            "WHERE intent_id = ?",
            (intent_id,),
        ).fetchone()
        if active is not None:
            raise ValueError("Consumed projection intent remains active.")

    def _write_projection(
        self,
        *,
        intent_id: str,
        daily_record_id: int,
        aggregate_revision_id: str,
        expected_mortality: int,
        created_at: datetime,
    ) -> None:
        old_mortality = self._daily_mortality(daily_record_id)
        self.connection.execute(
            """INSERT INTO population_projection_write_intents (
                   intent_id, daily_record_id, aggregate_revision_id,
                   expected_old_mortality, expected_mortality, status, created_at
               ) VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (
                intent_id,
                daily_record_id,
                aggregate_revision_id,
                old_mortality,
                expected_mortality,
                _dt(created_at),
            ),
        )
        self.connection.execute(
            """INSERT INTO population_projection_write_intent_current
               (daily_record_id, intent_id) VALUES (?, ?)""",
            (daily_record_id, intent_id),
        )
        self.connection.execute(
            "UPDATE daily_records SET mortality = ? WHERE id = ?",
            (expected_mortality, daily_record_id),
        )
        if self.connection.execute("SELECT changes()").fetchone()[0] != 1:
            raise ValueError("Projection update did not affect exactly one row.")
        self._assert_intent_consumed(intent_id)

    def invalidate_projection_intent(
        self, intent_id: str, *, invalidated_at: datetime, reason: str
    ) -> None:
        if not reason.strip():
            raise ValueError("Projection intent invalidation requires a reason.")
        with self._command():
            cursor = self.connection.execute(
                """UPDATE population_projection_write_intents
                   SET status = 'invalidated', invalidated_at = ?,
                       invalidation_reason = ?
                   WHERE intent_id = ? AND status = 'pending'""",
                (_dt(invalidated_at), reason, intent_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("Only a pending projection intent can be invalidated.")


class PopulationOpeningBasisRepository(_PopulationRepository):
    """Persist opening bases and their typed source references."""

    def create(
        self,
        basis: PopulationOpeningBasis,
        *,
        timezone_setting_id: str,
        actor_attribution: str = "self_reported",
        source_kinds: Mapping[int | str, str] | None = None,
    ) -> str:
        if basis.source_record_ids and source_kinds is None:
            raise ValueError("Typed source_kinds are required for opening evidence.")
        if basis.basis_type.value == "observed_count":
            if len(basis.source_record_ids) != 1:
                raise ValueError("Observed-count basis requires one count observation.")
            row = self.connection.execute(
                "SELECT status, count, observed_at FROM population_count_observations "
                "WHERE observation_id = ?",
                (str(basis.source_record_ids[0]),),
            ).fetchone()
            if (
                row is None
                or row["status"] != "observed"
                or row["count"] != basis.opening_population
                or row["observed_at"] != _dt(basis.effective_at)
            ):
                raise ValueError("Opening basis does not match its direct observation.")

        with self._command():
            self.connection.execute(
                """
                INSERT INTO population_opening_bases (
                    opening_id, flock_id, timezone_setting_id, opening_population,
                    basis_type, effective_at, recorded_at, source_type,
                    calculation_version, evidence_reference, known_limitations,
                    product_owner_approval_reference, actor_id, actor_attribution
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    basis.opening_id,
                    basis.flock_id,
                    timezone_setting_id,
                    basis.opening_population,
                    basis.basis_type.value,
                    _dt(basis.effective_at),
                    _dt(basis.recorded_at),
                    basis.source_type,
                    basis.calculation_version,
                    basis.evidence_reference,
                    _json(basis.known_limitations),
                    basis.product_owner_approval_reference,
                    basis.actor_id,
                    actor_attribution,
                ),
            )
            for source_id in basis.source_record_ids:
                self.connection.execute(
                    """
                    INSERT INTO population_opening_basis_sources (
                        opening_id, source_kind, source_record_id_type,
                        source_record_id
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        basis.opening_id,
                        source_kinds[source_id],
                        "integer" if isinstance(source_id, int) else "string",
                        str(source_id),
                    ),
                )
        return basis.opening_id


class MortalityContributionRepository(_PopulationRepository):
    """Persist independent contribution identities and immutable revisions."""

    def create(
        self,
        *,
        contribution_id: str,
        daily_record_id: int,
        source_namespace: str,
        recorded_at: datetime,
        actor_attribution: str,
        status: str,
        reported_quantity: int | None,
        source_reference: str | None = None,
        actor_id: str | None = None,
        idempotency_scope: str | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        payload = {
            "daily_record_id": daily_record_id,
            "source_namespace": source_namespace,
            "source_reference": source_reference,
            "recorded_at": _dt(recorded_at),
            "status": status,
            "reported_quantity": reported_quantity,
            "actor_attribution": actor_attribution,
            "actor_id": actor_id,
        }
        payload_hash = _hash(payload)
        if (idempotency_scope is None) != (idempotency_key is None):
            raise ValueError("Idempotency scope and key must be supplied together.")
        if idempotency_key is not None:
            prior = self.connection.execute(
                """SELECT contribution_id, payload_hash
                   FROM daily_mortality_contributions
                   WHERE idempotency_scope = ? AND idempotency_key = ?""",
                (idempotency_scope, idempotency_key),
            ).fetchone()
            if prior is not None:
                if prior["payload_hash"] != payload_hash:
                    raise ValueError(
                        "Idempotency key was reused with a different payload."
                    )
                return prior["contribution_id"]

        with self._command():
            self.connection.execute(
                """
                INSERT INTO daily_mortality_contributions (
                    contribution_id, daily_record_id, source_namespace,
                    source_reference, recorded_at, actor_id, actor_attribution,
                    idempotency_scope, idempotency_key, payload_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contribution_id,
                    daily_record_id,
                    source_namespace,
                    source_reference,
                    _dt(recorded_at),
                    actor_id,
                    actor_attribution,
                    idempotency_scope,
                    idempotency_key,
                    payload_hash if idempotency_key is not None else None,
                ),
            )
            self._insert_revision(
                contribution_id=contribution_id,
                daily_record_id=daily_record_id,
                revision_id=f"{contribution_id}:1",
                revision_number=1,
                status=status,
                reported_quantity=reported_quantity,
                recorded_at=recorded_at,
                source_reference=source_reference,
                actor_id=actor_id,
                actor_attribution=actor_attribution,
                previous_revision_id=None,
                correction_decision_id=None,
            )
            self.connection.execute(
                """INSERT INTO daily_mortality_contribution_current
                   (contribution_id, daily_record_id, revision_id)
                   VALUES (?, ?, ?)""",
                (contribution_id, daily_record_id, f"{contribution_id}:1"),
            )
        return contribution_id

    def append_revision(
        self,
        *,
        contribution_id: str,
        expected_revision_id: str,
        revision_id: str,
        status: str,
        reported_quantity: int | None,
        recorded_at: datetime,
        actor_attribution: str,
        source_reference: str | None = None,
        actor_id: str | None = None,
        correction_decision_id: str,
    ) -> str:
        current = self.connection.execute(
            """SELECT current.daily_record_id, current.revision_id,
                      revision.revision_number
               FROM daily_mortality_contribution_current AS current
               JOIN daily_mortality_contribution_revisions AS revision
                 ON revision.revision_id = current.revision_id
               WHERE current.contribution_id = ?""",
            (contribution_id,),
        ).fetchone()
        prior_revision = self.connection.execute(
            """SELECT contribution_id, daily_record_id, revision_number,
                      previous_revision_id, status, reported_quantity,
                      recorded_at, source_reference, actor_id, actor_attribution,
                      correction_decision_id
               FROM daily_mortality_contribution_revisions
               WHERE revision_id = ?""",
            (revision_id,),
        ).fetchone()
        if prior_revision is not None:
            if (
                prior_revision["contribution_id"] == contribution_id
                and prior_revision["daily_record_id"] == current["daily_record_id"]
                and prior_revision["revision_number"] == current["revision_number"] + 1
                and prior_revision["previous_revision_id"] == expected_revision_id
                and prior_revision["status"] == status
                and prior_revision["reported_quantity"] == reported_quantity
                and prior_revision["recorded_at"] == _dt(recorded_at)
                and prior_revision["source_reference"] == source_reference
                and prior_revision["actor_id"] == actor_id
                and prior_revision["actor_attribution"] == actor_attribution
                and prior_revision["correction_decision_id"] == correction_decision_id
            ):
                return revision_id
            raise ValueError("Revision ID already exists with different history.")
        if current is None or current["revision_id"] != expected_revision_id:
            raise ValueError("Contribution revision head changed; re-review required.")
        decision = self.connection.execute(
            """SELECT decision.outcome, decision.old_mortality_revision_id,
                      request.target_mortality_revision_id
               FROM population_correction_decisions AS decision
               JOIN population_correction_requests AS request
                 ON request.request_id = decision.request_id
               JOIN daily_mortality_aggregate_memberships AS membership
                 ON membership.aggregate_revision_id =
                    decision.old_mortality_revision_id
                AND membership.contribution_revision_id = ?
               JOIN daily_record_mortality_current AS aggregate_current
                 ON aggregate_current.daily_record_id = membership.daily_record_id
                AND aggregate_current.revision_id = decision.old_mortality_revision_id
               WHERE decision.decision_id = ?""",
            (expected_revision_id, correction_decision_id),
        ).fetchone()
        if (
            decision is None
            or decision["outcome"] != "approved"
            or decision["old_mortality_revision_id"]
            != decision["target_mortality_revision_id"]
        ):
            raise ValueError("Contribution revisions require an approved correction.")
        with self._command():
            self._insert_revision(
                contribution_id=contribution_id,
                daily_record_id=current["daily_record_id"],
                revision_id=revision_id,
                revision_number=current["revision_number"] + 1,
                status=status,
                reported_quantity=reported_quantity,
                recorded_at=recorded_at,
                source_reference=source_reference,
                actor_id=actor_id,
                actor_attribution=actor_attribution,
                previous_revision_id=expected_revision_id,
                correction_decision_id=correction_decision_id,
            )
        return revision_id

    def _insert_revision(
        self,
        *,
        contribution_id: str,
        daily_record_id: int,
        revision_id: str,
        revision_number: int,
        status: str,
        reported_quantity: int | None,
        recorded_at: datetime,
        source_reference: str | None,
        actor_id: str | None,
        actor_attribution: str,
        previous_revision_id: str | None,
        correction_decision_id: str | None,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO daily_mortality_contribution_revisions (
                revision_id, contribution_id, daily_record_id, revision_number,
                status, reported_quantity, recorded_at, source_reference, actor_id,
                actor_attribution, previous_revision_id, correction_decision_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                revision_id,
                contribution_id,
                daily_record_id,
                revision_number,
                status,
                reported_quantity,
                _dt(recorded_at),
                source_reference,
                actor_id,
                actor_attribution,
                previous_revision_id,
                correction_decision_id,
            ),
        )


class PopulationRepository(_PopulationRepository):
    """Persist canonical population events, aggregates, observations and corrections."""

    def select_canonical_daily_record(
        self,
        *,
        flock_id: int,
        reporting_date: date,
        daily_record_id: int,
        timezone_setting_id: str,
        period_start_utc: datetime,
    ) -> int:
        row = self.connection.execute(
            """SELECT record.id FROM daily_records AS record
               JOIN flocks AS flock ON flock.id = record.flock_id
               JOIN farm_reporting_timezone_history AS setting
                 ON setting.timezone_setting_id = ?
                AND setting.farm_id = flock.farm_id
                AND setting.effective_from_utc <= ?
                AND setting.effective_from_utc = (
                    SELECT MAX(latest.effective_from_utc)
                    FROM farm_reporting_timezone_history AS latest
                    WHERE latest.farm_id = flock.farm_id
                      AND latest.effective_from_utc <= ?
                )
               WHERE record.id = ? AND record.flock_id = ?
                 AND record.record_date = ?""",
            (
                timezone_setting_id,
                _dt(period_start_utc),
                _dt(period_start_utc),
                daily_record_id,
                flock_id,
                reporting_date.isoformat(),
            ),
        ).fetchone()
        if row is None:
            raise ValueError("Selected daily record or effective timezone is invalid.")
        existing = self.connection.execute(
            """SELECT daily_record_id, timezone_setting_id
               FROM ledger_daily_record_keys
               WHERE flock_id = ? AND farm_local_reporting_date = ?""",
            (flock_id, reporting_date.isoformat()),
        ).fetchone()
        if existing is not None:
            if (
                existing["daily_record_id"] != daily_record_id
                or existing["timezone_setting_id"] != timezone_setting_id
            ):
                raise ValueError("A different canonical daily row is already selected.")
            return daily_record_id
        with self._command():
            self.connection.execute(
                """INSERT INTO ledger_daily_record_keys (
                       flock_id, farm_local_reporting_date, daily_record_id,
                       timezone_setting_id
                   ) VALUES (?, ?, ?, ?)""",
                (
                    flock_id,
                    reporting_date.isoformat(),
                    daily_record_id,
                    timezone_setting_id,
                ),
            )
        return daily_record_id

    def create_initial_aggregate(
        self,
        revision: DailyRecordMortalityRevision,
        *,
        memberships: Mapping[str, str],
        actor_attribution: str = "self_reported",
        policy_version: str = POLICY_VERSION,
    ) -> str:
        current = self.connection.execute(
            "SELECT revision_id FROM daily_record_mortality_current "
            "WHERE daily_record_id = ?",
            (revision.daily_record_id,),
        ).fetchone()
        if current is not None:
            if current["revision_id"] == revision.revision_id:
                self._verify_aggregate_retry(
                    revision,
                    memberships,
                    actor_attribution=actor_attribution,
                    policy_version=policy_version,
                )
                return revision.revision_id
            raise ValueError("An initial aggregate already exists for this daily row.")
        self._validate_policy_dispositions(memberships, policy_version)
        total = self._membership_total(revision.daily_record_id, memberships)
        if total != revision.reported_mortality:
            raise ValueError(
                "Aggregate total does not equal additive accepted members."
            )
        with self._command():
            self._insert_aggregate(
                revision, actor_attribution, memberships, policy_version
            )
            self._insert_memberships(
                revision.daily_record_id, revision.revision_id, memberships
            )
            projection = self.connection.execute(
                "SELECT mortality FROM daily_records WHERE id = ?",
                (revision.daily_record_id,),
            ).fetchone()
            if projection is None or projection["mortality"] != total:
                raise ValueError(
                    "Initial aggregate must match the existing daily projection."
                )
            self.connection.execute(
                """INSERT INTO daily_record_mortality_current
                   (daily_record_id, revision_id) VALUES (?, ?)""",
                (revision.daily_record_id, revision.revision_id),
            )
        return revision.revision_id

    def append_aggregate(
        self,
        revision: DailyRecordMortalityRevision,
        *,
        expected_revision_id: str,
        memberships: Mapping[str, str],
        actor_attribution: str = "self_reported",
        policy_version: str = POLICY_VERSION,
    ) -> str:
        if revision.previous_revision_id != expected_revision_id:
            raise ValueError("Aggregate predecessor must match the expected head.")
        current = self.connection.execute(
            "SELECT revision_id FROM daily_record_mortality_current "
            "WHERE daily_record_id = ?",
            (revision.daily_record_id,),
        ).fetchone()
        if current is not None and current["revision_id"] == revision.revision_id:
            self._verify_aggregate_retry(
                revision,
                memberships,
                actor_attribution=actor_attribution,
                policy_version=policy_version,
            )
            return revision.revision_id
        key = self.connection.execute(
            """SELECT key.farm_local_reporting_date, key.timezone_setting_id,
                      setting.timezone_name
               FROM ledger_daily_record_keys AS key
               JOIN farm_reporting_timezone_history AS setting
                 ON setting.timezone_setting_id = key.timezone_setting_id
               WHERE key.daily_record_id = ?""",
            (revision.daily_record_id,),
        ).fetchone()
        if key is None:
            raise ValueError(
                "Select the canonical daily record before appending an aggregate."
            )
        if (
            key["farm_local_reporting_date"] != revision.record_date.isoformat()
            or key["timezone_name"] != revision.reporting_timezone
        ):
            raise ValueError(
                "Aggregate date/timezone differs from canonical selection."
            )
        self._validate_policy_dispositions(memberships, policy_version)
        total = self._membership_total(revision.daily_record_id, memberships)
        if total != revision.reported_mortality:
            raise ValueError(
                "Aggregate total does not equal additive accepted members."
            )
        with self._command():
            current = self.connection.execute(
                "SELECT revision_id FROM daily_record_mortality_current "
                "WHERE daily_record_id = ?",
                (revision.daily_record_id,),
            ).fetchone()
            if current is None or current["revision_id"] != expected_revision_id:
                raise ValueError("Aggregate revision head changed; retry the command.")
            self._insert_aggregate(
                revision, actor_attribution, memberships, policy_version
            )
            self._insert_memberships(
                revision.daily_record_id, revision.revision_id, memberships
            )
            intent_id = f"projection:{revision.revision_id}"
            self._write_projection(
                intent_id=intent_id,
                daily_record_id=revision.daily_record_id,
                aggregate_revision_id=revision.revision_id,
                expected_mortality=total,
                created_at=datetime.now(UTC),
            )
            self.connection.execute(
                """UPDATE daily_record_mortality_current SET revision_id = ?
                   WHERE daily_record_id = ? AND revision_id = ?""",
                (revision.revision_id, revision.daily_record_id, expected_revision_id),
            )
            if self.connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise ValueError("Aggregate current pointer changed concurrently.")
        return revision.revision_id

    def stage_mortality_correction_aggregate(
        self,
        revision: DailyRecordMortalityRevision,
        *,
        expected_revision_id: str,
        memberships: Mapping[str, str],
        policy_version: str = POLICY_VERSION,
        actor_attribution: str = "self_reported",
    ) -> str:
        current = self.connection.execute(
            """SELECT current.revision_id, aggregate.revision_number,
                      aggregate.record_date, aggregate.reporting_timezone,
                      aggregate.reporting_period_start, aggregate.reporting_period_end
               FROM daily_record_mortality_current AS current
               JOIN daily_mortality_aggregate_revisions AS aggregate
                 ON aggregate.revision_id = current.revision_id
               WHERE current.daily_record_id = ?""",
            (revision.daily_record_id,),
        ).fetchone()
        if (
            current is None
            or current["revision_id"] != expected_revision_id
            or revision.previous_revision_id != expected_revision_id
            or revision.revision_number != current["revision_number"] + 1
            or revision.record_date.isoformat() != current["record_date"]
            or revision.reporting_timezone != current["reporting_timezone"]
            or _dt(revision.reporting_period_start) != current["reporting_period_start"]
            or _dt(revision.reporting_period_end) != current["reporting_period_end"]
        ):
            raise ValueError(
                "Correction aggregate must append to the exact current head."
            )
        with self._command():
            self._validate_policy_dispositions(memberships, policy_version)
            self._insert_aggregate(
                revision, actor_attribution, memberships, policy_version
            )
        return revision.revision_id

    def _membership_total(
        self, daily_record_id: int, memberships: Mapping[str, str]
    ) -> int:
        total = 0
        seen: set[str] = set()
        for revision_id, disposition in memberships.items():
            if revision_id in seen:
                raise ValueError("A contribution revision may appear only once.")
            seen.add(revision_id)
            row = self.connection.execute(
                """SELECT revision.daily_record_id, revision.status,
                          revision.reported_quantity,
                          current.revision_id AS current_revision_id
                   FROM daily_mortality_contribution_revisions AS revision
                   LEFT JOIN daily_mortality_contribution_current AS current
                     ON current.contribution_id = revision.contribution_id
                   WHERE revision.revision_id = ?""",
                (revision_id,),
            ).fetchone()
            if row is None or row["daily_record_id"] != daily_record_id:
                raise ValueError(
                    "Aggregate membership must belong to the same daily row."
                )
            if disposition == "additive":
                if (
                    row["status"] != "reported"
                    or row["current_revision_id"] != revision_id
                ):
                    raise ValueError(
                        "Only current reported contributions may be additive."
                    )
                total += row["reported_quantity"]
            elif disposition not in {
                "corroborating",
                "overlapping",
                "excluded",
                "superseded",
                "pending",
            }:
                raise ValueError("Contribution disposition is not approved.")
        return total

    def _insert_memberships(
        self,
        daily_record_id: int,
        aggregate_revision_id: str,
        memberships: Mapping[str, str],
    ) -> None:
        for revision_id, disposition in memberships.items():
            self.connection.execute(
                """INSERT INTO daily_mortality_aggregate_memberships (
                       daily_record_id, aggregate_revision_id,
                       contribution_revision_id, disposition
                   ) VALUES (?, ?, ?, ?)""",
                (daily_record_id, aggregate_revision_id, revision_id, disposition),
            )

    def _policy(self, policy_version: str) -> tuple[str, str]:
        if policy_version != POLICY_VERSION:
            raise ValueError(
                f"Unsupported mortality aggregation policy: {policy_version}"
            )
        row = self.connection.execute(
            "SELECT definition_json, definition_hash "
            "FROM mortality_aggregation_policy_versions WHERE policy_version = ?",
            (policy_version,),
        ).fetchone()
        if (
            row is None
            or row["definition_hash"] != POLICY_DEFINITION_HASH
            or row["definition_json"] != POLICY_DEFINITION_JSON
        ):
            raise ValueError("Mortality aggregation policy registry is inconsistent.")
        return policy_version, POLICY_DEFINITION_HASH

    def _validate_policy_dispositions(
        self, memberships: Mapping[str, str], policy_version: str
    ) -> tuple[str, str]:
        version, policy_hash = self._policy(policy_version)
        allowed = {
            "additive",
            "corroborating",
            "overlapping",
            "excluded",
            "pending",
            "superseded",
        }
        if any(disposition not in allowed for disposition in memberships.values()):
            raise ValueError("Membership disposition is unsupported by policy v1.")
        return version, policy_hash

    def _manifest_hash(
        self, memberships: Mapping[str, str], policy_version: str
    ) -> str:
        version, policy_hash = self._validate_policy_dispositions(
            memberships, policy_version
        )
        return _hash(
            {
                "policy_version": version,
                "policy_hash": policy_hash,
                "memberships": canonical_membership_manifest(memberships),
            }
        )

    def _verify_aggregate_retry(
        self,
        revision: DailyRecordMortalityRevision,
        memberships: Mapping[str, str],
        *,
        actor_attribution: str,
        policy_version: str,
    ) -> None:
        row = self.connection.execute(
            "SELECT * FROM daily_mortality_aggregate_revisions "
            "WHERE daily_record_id = ? AND revision_id = ?",
            (revision.daily_record_id, revision.revision_id),
        ).fetchone()
        if row is None:
            raise ValueError("Aggregate retry conflicts with its original payload.")
        expected = (
            revision.revision_number,
            revision.record_date.isoformat(),
            revision.status.value,
            revision.reported_mortality,
            _dt(revision.recorded_at),
            revision.source_type,
            revision.source_reference,
            revision.actor_id,
            actor_attribution,
            revision.previous_revision_id,
            revision.reporting_timezone,
            _dt(revision.reporting_period_start),
            _dt(revision.reporting_period_end),
            policy_version,
            POLICY_DEFINITION_HASH,
            self._manifest_hash(memberships, policy_version),
        )
        actual = tuple(
            row[key]
            for key in (
                "revision_number",
                "record_date",
                "status",
                "reported_mortality",
                "recorded_at",
                "source_type",
                "source_reference",
                "actor_id",
                "actor_attribution",
                "previous_revision_id",
                "reporting_timezone",
                "reporting_period_start",
                "reporting_period_end",
                "aggregation_policy_version",
                "aggregation_policy_hash",
                "membership_manifest_hash",
            )
        )
        actual_memberships = {
            member["contribution_revision_id"]: member["disposition"]
            for member in self.connection.execute(
                "SELECT contribution_revision_id, disposition "
                "FROM daily_mortality_aggregate_memberships "
                "WHERE aggregate_revision_id = ?",
                (revision.revision_id,),
            )
        }
        if actual != expected or actual_memberships != dict(memberships):
            raise ValueError("Aggregate retry conflicts with its original payload.")

    def _insert_aggregate(
        self,
        revision: DailyRecordMortalityRevision,
        actor_attribution: str,
        memberships: Mapping[str, str],
        policy_version: str,
    ) -> None:
        policy_version, policy_hash = self._validate_policy_dispositions(
            memberships, policy_version
        )
        manifest_hash = self._manifest_hash(memberships, policy_version)
        self.connection.execute(
            """INSERT INTO daily_mortality_aggregate_revisions (
                   revision_id, daily_record_id, revision_number, record_date,
                   status, reported_mortality, recorded_at, source_type,
                   source_reference, actor_id, actor_attribution,
                   previous_revision_id, reporting_timezone,
                   reporting_period_start, reporting_period_end,
                   aggregation_policy_version, aggregation_policy_hash,
                   membership_manifest_hash
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                revision.revision_id,
                revision.daily_record_id,
                revision.revision_number,
                revision.record_date.isoformat(),
                revision.status.value,
                revision.reported_mortality,
                _dt(revision.recorded_at),
                revision.source_type,
                revision.source_reference,
                revision.actor_id,
                actor_attribution,
                revision.previous_revision_id,
                revision.reporting_timezone,
                _dt(revision.reporting_period_start),
                _dt(revision.reporting_period_end),
                policy_version,
                policy_hash,
                manifest_hash,
            ),
        )

    def create_event(
        self,
        event: PopulationEvent,
        *,
        actor_attribution: str = "self_reported",
        ledger_origin: str = "canonical",
        canonical_contribution_revision_id: str | None = None,
        canonical_aggregate_revision_id: str | None = None,
        correction_decision_id: str | None = None,
    ) -> str:
        if event.idempotency_key is not None:
            payload_hash = self._event_hash(
                event,
                ledger_origin,
                actor_attribution=actor_attribution,
                canonical_contribution_revision_id=canonical_contribution_revision_id,
                canonical_aggregate_revision_id=canonical_aggregate_revision_id,
                correction_decision_id=correction_decision_id,
            )
            prior = self.connection.execute(
                """SELECT event_id, payload_hash FROM population_events
                   WHERE idempotency_scope = 'population_event'
                     AND idempotency_key = ?""",
                (event.idempotency_key,),
            ).fetchone()
            if prior is not None:
                if prior["payload_hash"] != payload_hash:
                    raise ValueError("Event idempotency key payload mismatch.")
                return prior["event_id"]
        with self._command():
            self._insert_event(
                event,
                actor_attribution=actor_attribution,
                ledger_origin=ledger_origin,
                canonical_contribution_revision_id=canonical_contribution_revision_id,
                canonical_aggregate_revision_id=canonical_aggregate_revision_id,
                correction_decision_id=correction_decision_id,
            )
        return event.event_id

    @staticmethod
    def _event_hash(
        event: PopulationEvent,
        ledger_origin: str,
        *,
        actor_attribution: str,
        canonical_contribution_revision_id: str | None = None,
        canonical_aggregate_revision_id: str | None = None,
        correction_decision_id: str | None = None,
    ) -> str:
        return _hash(
            {
                "flock_id": event.flock_id,
                "kind": event.kind.value,
                "quantity": event.quantity,
                "precision": event.reporting_precision.value,
                "effective_at": _dt(event.effective_at),
                "period_start": _dt(event.effective_period_start),
                "period_end": _dt(event.effective_period_end),
                "reporting_date": _date(event.reporting_date),
                "reporting_timezone": event.reporting_timezone,
                "source_type": event.source_type,
                "source_reference": event.source_reference,
                "recorded_at": _dt(event.recorded_at),
                "actor_id": event.actor_id,
                "actor_attribution": actor_attribution,
                "reason": event.reason,
                "adjustment_direction": (
                    event.adjustment_direction.value
                    if event.adjustment_direction
                    else None
                ),
                "daily_record_id": event.daily_record_id,
                "mortality_revision_id": event.mortality_revision_id,
                "transfer_id": event.transfer_id,
                "counterparty_flock_id": event.counterparty_flock_id,
                "correction_decision_id": correction_decision_id,
                "reversal_of_event_id": event.reversal_of_event_id,
                "canonical_contribution_revision_id": (
                    canonical_contribution_revision_id
                ),
                "canonical_aggregate_revision_id": canonical_aggregate_revision_id,
                "ledger_origin": ledger_origin,
            }
        )

    def _insert_event(
        self,
        event: PopulationEvent,
        *,
        actor_attribution: str,
        ledger_origin: str,
        canonical_contribution_revision_id: str | None = None,
        canonical_aggregate_revision_id: str | None = None,
        correction_decision_id: str | None = None,
        transfer_id: str | None = None,
        counterparty_flock_id: int | None = None,
    ) -> None:
        idem = event.idempotency_key
        idem_hash = self._event_hash(
            event,
            ledger_origin,
            actor_attribution=actor_attribution,
            canonical_contribution_revision_id=canonical_contribution_revision_id,
            canonical_aggregate_revision_id=canonical_aggregate_revision_id,
            correction_decision_id=correction_decision_id,
        )
        self.connection.execute(
            """INSERT INTO population_events (
                event_id, flock_id, event_kind, quantity, reporting_precision,
                effective_at, effective_period_start, effective_period_end,
                reporting_date, reporting_timezone, recorded_at, source_type,
                source_reference, actor_id, actor_attribution, adjustment_direction,
                reason, daily_record_id, mortality_revision_id, transfer_id,
                counterparty_flock_id, correction_decision_id, reversal_of_event_id,
                idempotency_scope, idempotency_key, payload_hash, ledger_origin,
                canonical_contribution_revision_id, canonical_aggregate_revision_id
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?
            )""",
            (
                event.event_id,
                event.flock_id,
                event.kind.value,
                event.quantity,
                event.reporting_precision.value,
                _dt(event.effective_at),
                _dt(event.effective_period_start),
                _dt(event.effective_period_end),
                _date(event.reporting_date),
                event.reporting_timezone,
                _dt(event.recorded_at),
                event.source_type,
                event.source_reference,
                event.actor_id,
                actor_attribution,
                event.adjustment_direction.value
                if event.adjustment_direction
                else None,
                event.reason,
                event.daily_record_id,
                event.mortality_revision_id,
                transfer_id or event.transfer_id,
                counterparty_flock_id or event.counterparty_flock_id,
                correction_decision_id,
                event.reversal_of_event_id,
                "population_event" if idem is not None else None,
                idem,
                idem_hash if idem is not None else None,
                ledger_origin,
                canonical_contribution_revision_id,
                canonical_aggregate_revision_id,
            ),
        )

    def create_count_observation(self, observation: PopulationCountObservation) -> str:
        prior = self.connection.execute(
            "SELECT * FROM population_count_observations WHERE observation_id = ?",
            (observation.observation_id,),
        ).fetchone()
        if prior is not None:
            expected = (
                observation.flock_id,
                observation.status.value,
                observation.count,
                _dt(observation.observed_at),
                _dt(observation.recorded_at),
                observation.source_type,
                observation.method,
                _date(observation.reporting_date),
                observation.reporting_timezone,
                observation.source_reference,
                observation.actor_id,
                _json(observation.coverage_limitations),
                observation.evidence_reference,
                observation.notes,
            )
            actual = tuple(
                prior[column]
                for column in (
                    "flock_id",
                    "status",
                    "count",
                    "observed_at",
                    "recorded_at",
                    "source_type",
                    "method",
                    "reporting_date",
                    "reporting_timezone",
                    "source_reference",
                    "actor_id",
                    "coverage_limitations",
                    "evidence_reference",
                    "notes",
                )
            )
            if actual == expected:
                return observation.observation_id
            raise ValueError("Observation ID already exists with different content.")
        with self._command():
            self.connection.execute(
                """INSERT INTO population_count_observations (
                    observation_id, flock_id, status, count, observed_at, recorded_at,
                    source_type, method, reporting_date, reporting_timezone,
                    source_reference, actor_id, actor_attribution,
                    coverage_limitations, evidence_reference, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    observation.observation_id,
                    observation.flock_id,
                    observation.status.value,
                    observation.count,
                    _dt(observation.observed_at),
                    _dt(observation.recorded_at),
                    observation.source_type,
                    observation.method,
                    _date(observation.reporting_date),
                    observation.reporting_timezone,
                    observation.source_reference,
                    observation.actor_id,
                    "self_reported",
                    _json(observation.coverage_limitations),
                    observation.evidence_reference,
                    observation.notes,
                ),
            )
        return observation.observation_id

    def get_count_observation_history(self, flock_id: int) -> list[dict[str, Any]]:
        """Return immutable observed-count records for one flock in stable order."""
        rows = self.connection.execute(
            """SELECT observation_id, flock_id, status, count, observed_at,
                      recorded_at, source_type, method, reporting_date,
                      reporting_timezone, source_reference, actor_id,
                      actor_attribution, coverage_limitations,
                      evidence_reference, notes
               FROM population_count_observations
               WHERE flock_id = ?
               ORDER BY recorded_at, observation_id""",
            (flock_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_farm_reporting_timezone_history(self, farm_id: int) -> list[dict[str, Any]]:
        """Return immutable timezone settings in effective-time order."""
        rows = self.connection.execute(
            """SELECT timezone_setting_id, farm_id, timezone_name,
                      effective_from_utc, recorded_at_utc
               FROM farm_reporting_timezone_history
               WHERE farm_id = ?
               ORDER BY effective_from_utc, timezone_setting_id""",
            (farm_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_effective_farm_reporting_timezone(
        self, farm_id: int, at_utc: datetime
    ) -> str | None:
        """Resolve the timezone setting effective at a UTC instant."""
        row = self.connection.execute(
            """SELECT timezone_name
               FROM farm_reporting_timezone_history
               WHERE farm_id = ? AND effective_from_utc <= ?
               ORDER BY effective_from_utc DESC, timezone_setting_id DESC
               LIMIT 1""",
            (farm_id, _dt(at_utc)),
        ).fetchone()
        return row["timezone_name"] if row is not None else None

    def post_transfer(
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
        correction_decision_id: str | None = None,
        out_event_id: str | None = None,
        in_event_id: str | None = None,
    ) -> str:
        payload = {
            "source": source_flock_id,
            "destination": destination_flock_id,
            "quantity": quantity,
            "effective_at": _dt(effective_at),
            "recorded_at": _dt(recorded_at),
            "source_type": source_type,
            "source_reference": source_reference,
            "counterparty_reference": counterparty_reference,
            "actor_attribution": actor_attribution,
            "correction_decision_id": correction_decision_id,
            # Explicit IDs are logical command fields. Omitted IDs are derived
            # from the selected transfer ID and remain retry-generated values.
            "out_event_id": out_event_id,
            "in_event_id": in_event_id,
        }
        payload_hash = _hash(payload)
        if idempotency_key is not None:
            prior = self.connection.execute(
                "SELECT transfer_id, payload_hash FROM population_transfers "
                "WHERE idempotency_scope = 'transfer' AND idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if prior is not None:
                if prior["payload_hash"] != payload_hash:
                    raise ValueError("Transfer idempotency key payload mismatch.")
                return prior["transfer_id"]
        farm_ids = self.connection.execute(
            "SELECT id, farm_id FROM flocks WHERE id IN (?, ?)",
            (source_flock_id, destination_flock_id),
        ).fetchall()
        if len(farm_ids) != 2 or farm_ids[0]["farm_id"] != farm_ids[1]["farm_id"]:
            raise ValueError("Cross-farm transfers are disabled.")
        if source_flock_id == destination_flock_id:
            raise ValueError("Transfer source and destination must differ.")
        with self._command():
            self.connection.execute(
                """INSERT INTO population_transfers (
                    transfer_id, source_flock_id, destination_flock_id, quantity,
                    effective_at, recorded_at, source_type, source_reference,
                    counterparty_reference, idempotency_scope, idempotency_key,
                    payload_hash, correction_decision_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    transfer_id,
                    source_flock_id,
                    destination_flock_id,
                    quantity,
                    _dt(effective_at),
                    _dt(recorded_at),
                    source_type,
                    source_reference,
                    counterparty_reference,
                    "transfer" if idempotency_key else None,
                    idempotency_key,
                    payload_hash if idempotency_key else None,
                    correction_decision_id,
                ),
            )
            for event_id, kind, flock_id, counterparty in (
                (
                    out_event_id or f"{transfer_id}:out",
                    "transfer_out",
                    source_flock_id,
                    destination_flock_id,
                ),
                (
                    in_event_id or f"{transfer_id}:in",
                    "transfer_in",
                    destination_flock_id,
                    source_flock_id,
                ),
            ):
                event = PopulationEvent(
                    event_id=event_id,
                    flock_id=flock_id,
                    kind=PopulationEventKind(kind),
                    quantity=quantity,
                    reporting_precision=PopulationReportingPrecision.EXACT_INSTANT,
                    recorded_at=recorded_at,
                    source_type=source_type,
                    effective_at=effective_at,
                    source_reference=source_reference,
                    transfer_id=transfer_id,
                    counterparty_flock_id=counterparty,
                )
                self._insert_event(
                    event,
                    actor_attribution=actor_attribution,
                    ledger_origin="canonical",
                    correction_decision_id=correction_decision_id,
                    transfer_id=transfer_id,
                    counterparty_flock_id=counterparty,
                )
            self.connection.execute(
                """INSERT INTO population_transfer_postings
                   (transfer_id, posted_at, actor_attribution)
                   VALUES (?, ?, ?)""",
                (transfer_id, _dt(recorded_at), actor_attribution),
            )
        return transfer_id

    def create_correction_request(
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
        idempotency_scope: str | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        targets = (
            target_population_event_id,
            target_transfer_id,
            target_mortality_revision_id,
        )
        if sum(target is not None for target in targets) != 1:
            raise ValueError("A correction request must identify exactly one target.")
        if (idempotency_scope is None) != (idempotency_key is None):
            raise ValueError("Idempotency scope and key must be supplied together.")
        payload_json = _json(proposed_payload)
        payload_hash = _hash(
            {
                "targets": targets,
                "target_snapshot": target_snapshot,
                "payload": proposed_payload,
                "reason": correction_reason,
                "requested_by_actor_id": requested_by_actor_id,
                "requester_attribution": requester_attribution,
                "requested_at": _dt(requested_at),
                "recorded_at": _dt(recorded_at),
            }
        )
        if idempotency_key is not None:
            prior = self.connection.execute(
                """SELECT request_id, payload_hash FROM population_correction_requests
                   WHERE idempotency_scope = ? AND idempotency_key = ?""",
                (idempotency_scope, idempotency_key),
            ).fetchone()
            if prior is not None:
                if prior["payload_hash"] != payload_hash:
                    raise ValueError("Correction idempotency key payload mismatch.")
                return prior["request_id"]
        with self._command():
            self.connection.execute(
                """INSERT INTO population_correction_requests (
                    request_id, target_population_event_id, target_transfer_id,
                    target_mortality_revision_id, target_snapshot, proposed_payload,
                    payload_format_version, correction_reason, requested_by_actor_id,
                    requester_attribution, requested_at, recorded_at,
                    idempotency_scope, idempotency_key, payload_hash
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    request_id,
                    target_population_event_id,
                    target_transfer_id,
                    target_mortality_revision_id,
                    target_snapshot,
                    payload_json,
                    correction_reason,
                    requested_by_actor_id,
                    requester_attribution,
                    _dt(requested_at),
                    _dt(recorded_at),
                    idempotency_scope,
                    idempotency_key,
                    payload_hash if idempotency_key is not None else None,
                ),
            )
        return request_id

    def record_correction_decision(
        self,
        *,
        decision_id: str,
        request_id: str,
        outcome: str,
        decision_reason: str,
        decision_at: datetime,
        recorded_at: datetime,
        decider_attribution: str,
        old_mortality_revision_id: str | None = None,
        new_mortality_revision_id: str | None = None,
        decided_by_actor_id: str | None = None,
    ) -> str:
        with self._command():
            self.connection.execute(
                """INSERT INTO population_correction_decisions (
                    decision_id, request_id, outcome, decision_reason,
                    decided_by_actor_id, decider_attribution, decision_at,
                    recorded_at, old_mortality_revision_id, new_mortality_revision_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    decision_id,
                    request_id,
                    outcome,
                    decision_reason,
                    decided_by_actor_id,
                    decider_attribution,
                    _dt(decision_at),
                    _dt(recorded_at),
                    old_mortality_revision_id,
                    new_mortality_revision_id,
                ),
            )
        return decision_id

    def complete_event_correction(
        self,
        *,
        decision_id: str,
        reversal_event_id: str,
        replacement: PopulationEvent,
        recorded_at: datetime,
        actor_attribution: str,
    ) -> str:
        with self._command():
            decision = self._approved_request(decision_id)
            request = decision["request"]
            command_hash = _hash(
                {
                    "request_id": request["request_id"],
                    "approved_payload": request["proposed_payload"],
                    "reversal_event_id": reversal_event_id,
                    "replacement_event_id": replacement.event_id,
                    "replacement_payload": self._event_hash(
                        replacement,
                        "canonical",
                        actor_attribution=actor_attribution,
                        correction_decision_id=decision_id,
                    ),
                }
            )
            if self._already_completed(decision_id, "event_correction", command_hash):
                return decision_id
            target_id = request["target_population_event_id"]
            if target_id is None:
                raise ValueError("Event correction must target an ordinary event.")
            target = self.connection.execute(
                "SELECT * FROM population_events WHERE event_id = ?", (target_id,)
            ).fetchone()
            if target is None or target["transfer_id"] is not None:
                raise ValueError("Transfer legs require paired transfer correction.")
            reversal = self._reverse_row(
                target, reversal_event_id, recorded_at, decision_id
            )
            self._insert_event(
                reversal,
                actor_attribution=actor_attribution,
                ledger_origin="canonical",
                correction_decision_id=decision_id,
            )
            self._insert_event(
                replacement,
                actor_attribution=actor_attribution,
                ledger_origin="canonical",
                correction_decision_id=decision_id,
            )
            self._insert_effect(
                decision_id,
                request["request_id"],
                "event_reversal",
                target_event_id=target_id,
                result_event_id=reversal_event_id,
            )
            self._insert_effect(
                decision_id,
                request["request_id"],
                "event_replacement",
                target_event_id=target_id,
                result_event_id=replacement.event_id,
            )
            self._complete_marker(
                decision_id,
                "event_correction",
                2,
                recorded_at,
                actor_attribution,
                command_hash,
            )
        return decision_id

    def complete_transfer_correction(
        self,
        *,
        decision_id: str,
        reversal_out_event: PopulationEvent,
        reversal_in_event: PopulationEvent,
        recorded_at: datetime,
        actor_attribution: str,
        replacement_transfer: Mapping[str, Any] | None = None,
    ) -> str:
        with self._command():
            expected_kind = (
                "transfer_replacement"
                if replacement_transfer is not None
                else "transfer_cancellation"
            )
            decision = self._approved_request(decision_id)
            request = decision["request"]
            replacement_payload = None
            if replacement_transfer is not None:
                replacement_payload = {
                    key: _dt(value) if isinstance(value, datetime) else value
                    for key, value in replacement_transfer.items()
                }
            command_hash = _hash(
                {
                    "request_id": request["request_id"],
                    "approved_payload": request["proposed_payload"],
                    "reversal_out": self._event_hash(
                        reversal_out_event,
                        "canonical",
                        actor_attribution=actor_attribution,
                        correction_decision_id=decision_id,
                    ),
                    "reversal_out_id": reversal_out_event.event_id,
                    "reversal_in": self._event_hash(
                        reversal_in_event,
                        "canonical",
                        actor_attribution=actor_attribution,
                        correction_decision_id=decision_id,
                    ),
                    "reversal_in_id": reversal_in_event.event_id,
                    "replacement_transfer": replacement_payload,
                }
            )
            if self._already_completed(decision_id, expected_kind, command_hash):
                return decision_id
            transfer_id = request["target_transfer_id"]
            if transfer_id is None:
                raise ValueError("Transfer correction must target a transfer header.")
            original = self.connection.execute(
                "SELECT * FROM population_transfers WHERE transfer_id = ?",
                (transfer_id,),
            ).fetchone()
            legs = self.connection.execute(
                "SELECT * FROM population_events "
                "WHERE transfer_id = ? ORDER BY event_kind",
                (transfer_id,),
            ).fetchall()
            by_kind = {row["event_kind"]: row for row in legs}
            if set(by_kind) != {"transfer_in", "transfer_out"}:
                raise ValueError("A posted transfer must have exactly two legs.")
            for event, kind in (
                (reversal_out_event, "transfer_out"),
                (reversal_in_event, "transfer_in"),
            ):
                target = by_kind[kind]
                reversal = self._reverse_row(
                    target, event.event_id, recorded_at, decision_id
                )
                self._insert_event(
                    reversal,
                    actor_attribution=actor_attribution,
                    ledger_origin="canonical",
                    correction_decision_id=decision_id,
                )
                self._insert_effect(
                    decision_id,
                    request["request_id"],
                    "transfer_reversal",
                    target_event_id=target["event_id"],
                    target_transfer_id=transfer_id,
                    result_event_id=event.event_id,
                )
            marker_kind = "transfer_cancellation"
            effect_count = 2
            if replacement_transfer is not None:
                replacement_id = str(replacement_transfer["transfer_id"])
                self.post_transfer(
                    transfer_id=replacement_id,
                    source_flock_id=original["source_flock_id"],
                    destination_flock_id=original["destination_flock_id"],
                    quantity=int(replacement_transfer["quantity"]),
                    effective_at=replacement_transfer["effective_at"],
                    recorded_at=recorded_at,
                    source_type=original["source_type"],
                    actor_attribution=actor_attribution,
                    source_reference=original["source_reference"],
                    correction_decision_id=decision_id,
                    out_event_id=str(replacement_transfer["out_event_id"]),
                    in_event_id=str(replacement_transfer["in_event_id"]),
                )
                for original_kind, new_event_id in (
                    ("transfer_out", replacement_transfer["out_event_id"]),
                    ("transfer_in", replacement_transfer["in_event_id"]),
                ):
                    self._insert_effect(
                        decision_id,
                        request["request_id"],
                        "transfer_replacement",
                        target_event_id=by_kind[original_kind]["event_id"],
                        target_transfer_id=transfer_id,
                        result_event_id=str(new_event_id),
                        result_transfer_id=replacement_id,
                    )
                marker_kind = "transfer_replacement"
                effect_count = 4
            self._complete_marker(
                decision_id,
                marker_kind,
                effect_count,
                recorded_at,
                actor_attribution,
                command_hash,
            )
        return decision_id

    def complete_mortality_correction(
        self,
        *,
        decision_id: str,
        contribution_id: str,
        expected_contribution_revision_id: str,
        successor_revision_id: str,
        successor_status: str,
        successor_quantity: int | None,
        source_reference: str | None,
        recorded_at: datetime,
        actor_attribution: str,
        memberships: Mapping[str, str],
        reversal_event_id: str,
        replacement_event: PopulationEvent | None = None,
    ) -> str:
        with self._command():
            decision = self._approved_request(decision_id)
            request = decision["request"]
            decision_row = decision["decision"]
            command_hash = _hash(
                {
                    "request_id": request["request_id"],
                    "approved_payload": request["proposed_payload"],
                    "contribution_id": contribution_id,
                    "expected_contribution_revision_id": (
                        expected_contribution_revision_id
                    ),
                    "successor_revision_id": successor_revision_id,
                    "successor_status": successor_status,
                    "successor_quantity": successor_quantity,
                    "source_reference": source_reference,
                    "actor_attribution": actor_attribution,
                    "memberships": canonical_membership_manifest(memberships),
                    "reversal_event_id": reversal_event_id,
                    "replacement_event_id": (
                        replacement_event.event_id if replacement_event else None
                    ),
                    "replacement_event_payload": (
                        self._event_hash(
                            replacement_event,
                            "canonical",
                            actor_attribution=actor_attribution,
                            canonical_contribution_revision_id=successor_revision_id,
                            canonical_aggregate_revision_id=(
                                decision_row["new_mortality_revision_id"]
                            ),
                            correction_decision_id=decision_id,
                        )
                        if replacement_event
                        else None
                    ),
                }
            )
            if self._already_completed(
                decision_id, "mortality_correction", command_hash
            ):
                return decision_id
            if (
                request["target_mortality_revision_id"]
                != decision_row["old_mortality_revision_id"]
            ):
                raise ValueError(
                    "Mortality correction target differs from approved head."
                )
            payload = json.loads(request["proposed_payload"])
            if (
                payload.get("version") != 1
                or payload.get("operation") != "mortality_correction"
                or payload.get("target_aggregate_revision_id")
                != request["target_mortality_revision_id"]
                or payload.get("replacement_aggregate_revision_id")
                != decision_row["new_mortality_revision_id"]
                or payload.get("target_contribution_revision_id")
                != expected_contribution_revision_id
                or payload.get("replacement_contribution_revision_id")
                != successor_revision_id
                or payload.get("replacement_quantity") != successor_quantity
            ):
                raise ValueError(
                    "Mortality correction differs from the approved payload."
                )
            old_revision_id = expected_contribution_revision_id
            successor = self.connection.execute(
                """SELECT current.daily_record_id, old.revision_number,
                          old.contribution_id
                   FROM daily_mortality_contribution_current AS current
                   JOIN daily_mortality_contribution_revisions AS old
                     ON old.revision_id = current.revision_id
                   WHERE current.contribution_id = ?
                     AND current.revision_id = ?""",
                (contribution_id, old_revision_id),
            ).fetchone()
            if successor is None:
                raise ValueError(
                    "Contribution revision head changed; re-review required."
                )
            new_aggregate_id = decision_row["new_mortality_revision_id"]
            aggregate = self.connection.execute(
                """SELECT daily_record_id, revision_number, previous_revision_id,
                          reported_mortality, status, aggregation_policy_version,
                          aggregation_policy_hash, membership_manifest_hash
                   FROM daily_mortality_aggregate_revisions
                   WHERE revision_id = ?""",
                (new_aggregate_id,),
            ).fetchone()
            if (
                aggregate is None
                or payload.get("replacement_aggregate_total")
                != aggregate["reported_mortality"]
                or payload.get("aggregation_policy_version")
                != aggregate["aggregation_policy_version"]
                or payload.get("aggregation_policy_hash")
                != aggregate["aggregation_policy_hash"]
                or payload.get("membership_manifest_hash")
                != aggregate["membership_manifest_hash"]
            ):
                raise ValueError(
                    "Approved aggregate successor differs from the payload."
                )
            current_aggregate = self.connection.execute(
                "SELECT revision_id FROM daily_record_mortality_current "
                "WHERE daily_record_id = ?",
                (successor["daily_record_id"],),
            ).fetchone()
            if (
                aggregate is None
                or aggregate["daily_record_id"] != successor["daily_record_id"]
                or aggregate["status"] != "reported"
                or aggregate["previous_revision_id"]
                != decision_row["old_mortality_revision_id"]
                or aggregate["aggregation_policy_version"] != POLICY_VERSION
                or aggregate["aggregation_policy_hash"] != POLICY_DEFINITION_HASH
                or aggregate["membership_manifest_hash"]
                != self._manifest_hash(memberships, POLICY_VERSION)
                or current_aggregate is None
                or current_aggregate["revision_id"]
                != decision_row["old_mortality_revision_id"]
            ):
                raise ValueError(
                    "Approved aggregate successor does not match the current head."
                )

            linked = self.connection.execute(
                """SELECT * FROM population_events
                   WHERE event_kind = 'mortality'
                     AND canonical_contribution_revision_id = ?
                     AND canonical_aggregate_revision_id = ?""",
                (old_revision_id, decision_row["old_mortality_revision_id"]),
            ).fetchone()
            if linked is None and replacement_event is not None:
                raise ValueError(
                    "Unlinked source correction must not fabricate an event."
                )
            if (
                linked is not None
                and successor_status == "reported"
                and successor_quantity
                and replacement_event is None
            ):
                raise ValueError(
                    "A positive linked correction requires a replacement event."
                )
            if (
                linked is not None
                and (successor_status != "reported" or not successor_quantity)
                and replacement_event is not None
            ):
                raise ValueError(
                    "Zero or missing mortality cannot create a movement event."
                )

            existing_successor = self.connection.execute(
                """SELECT contribution_id, daily_record_id, revision_number,
                          status, reported_quantity, previous_revision_id,
                          correction_decision_id
                   FROM daily_mortality_contribution_revisions
                   WHERE revision_id = ?""",
                (successor_revision_id,),
            ).fetchone()
            if existing_successor is None:
                self.connection.execute(
                    """INSERT INTO daily_mortality_contribution_revisions (
                           revision_id, contribution_id, daily_record_id,
                           revision_number, status, reported_quantity, recorded_at,
                           source_reference, actor_attribution, previous_revision_id,
                           correction_decision_id
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        successor_revision_id,
                        contribution_id,
                        successor["daily_record_id"],
                        successor["revision_number"] + 1,
                        successor_status,
                        successor_quantity,
                        _dt(recorded_at),
                        source_reference,
                        actor_attribution,
                        old_revision_id,
                        decision_id,
                    ),
                )
            elif (
                existing_successor["contribution_id"] != contribution_id
                or existing_successor["daily_record_id"] != successor["daily_record_id"]
                or existing_successor["revision_number"]
                != successor["revision_number"] + 1
                or existing_successor["status"] != successor_status
                or existing_successor["reported_quantity"] != successor_quantity
                or existing_successor["previous_revision_id"] != old_revision_id
                or existing_successor["correction_decision_id"] != decision_id
            ):
                raise ValueError(
                    "Successor revision ID conflicts with approved payload."
                )
            self._insert_memberships(
                successor["daily_record_id"], new_aggregate_id, memberships
            )
            pointer = self.connection.execute(
                """UPDATE daily_mortality_contribution_current
                   SET revision_id = ? WHERE contribution_id = ? AND revision_id = ?""",
                (successor_revision_id, contribution_id, old_revision_id),
            )
            if pointer.rowcount != 1:
                raise ValueError("Contribution pointer changed during correction.")
            self._validate_policy_dispositions(memberships, POLICY_VERSION)
            total = self._membership_total(successor["daily_record_id"], memberships)
            if total != aggregate["reported_mortality"]:
                raise ValueError("Corrected aggregate total disagrees with membership.")
            key = self.connection.execute(
                "SELECT 1 FROM ledger_daily_record_keys WHERE daily_record_id = ?",
                (successor["daily_record_id"],),
            ).fetchone()
            if key is not None:
                self._write_projection(
                    intent_id=f"projection:{decision_id}",
                    daily_record_id=successor["daily_record_id"],
                    aggregate_revision_id=new_aggregate_id,
                    expected_mortality=total,
                    created_at=recorded_at,
                )
            else:
                self.connection.execute(
                    "UPDATE daily_records SET mortality = ? WHERE id = ?",
                    (total, successor["daily_record_id"]),
                )
            self.connection.execute(
                """UPDATE daily_record_mortality_current SET revision_id = ?
                   WHERE daily_record_id = ? AND revision_id = ?""",
                (
                    new_aggregate_id,
                    successor["daily_record_id"],
                    decision_row["old_mortality_revision_id"],
                ),
            )
            if self.connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise ValueError("Aggregate pointer changed during correction.")

            effect_count = 1
            self._insert_effect(
                decision_id,
                request["request_id"],
                "contribution_revision",
                target_revision_id=old_revision_id,
                result_revision_id=successor_revision_id,
            )
            if linked is not None:
                reversal = self._reverse_row(
                    linked, reversal_event_id, recorded_at, decision_id
                )
                self._insert_event(
                    reversal,
                    actor_attribution=actor_attribution,
                    ledger_origin="canonical",
                    correction_decision_id=decision_id,
                )
                self._insert_effect(
                    decision_id,
                    request["request_id"],
                    "event_reversal",
                    target_event_id=linked["event_id"],
                    result_event_id=reversal_event_id,
                )
                effect_count += 1
                if replacement_event is not None:
                    self._insert_event(
                        replacement_event,
                        actor_attribution=actor_attribution,
                        ledger_origin="canonical",
                        canonical_contribution_revision_id=successor_revision_id,
                        canonical_aggregate_revision_id=new_aggregate_id,
                        correction_decision_id=decision_id,
                    )
                    self._insert_effect(
                        decision_id,
                        request["request_id"],
                        "event_replacement",
                        target_event_id=linked["event_id"],
                        result_event_id=replacement_event.event_id,
                    )
                    effect_count += 1
            self._complete_marker(
                decision_id,
                "mortality_correction",
                effect_count,
                recorded_at,
                actor_attribution,
                command_hash,
            )
        return decision_id

    def _approved_request(self, decision_id: str) -> dict[str, Any]:
        row = self.connection.execute(
            """SELECT decision.*, request.*,
                      decision.decision_id AS approved_decision_id,
                      request.request_id AS approved_request_id
               FROM population_correction_decisions AS decision
               JOIN population_correction_requests AS request
                 ON request.request_id = decision.request_id
               WHERE decision.decision_id = ? AND decision.outcome = 'approved'""",
            (decision_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Correction decision is not approved.")
        return {"decision": dict(row), "request": dict(row)}

    def _already_completed(
        self, decision_id: str, expected_kind: str, command_hash: str
    ) -> bool:
        marker = self.connection.execute(
            "SELECT completion_kind, completion_payload_hash "
            "FROM population_correction_completion_markers "
            "WHERE decision_id = ?",
            (decision_id,),
        ).fetchone()
        if marker is None:
            return False
        if marker["completion_kind"] != expected_kind:
            raise ValueError("Correction was completed under a different operation.")
        if marker["completion_payload_hash"] != command_hash:
            raise ValueError("Completed correction retry payload differs.")
        return True

    @staticmethod
    def _reverse_row(
        target: Mapping[str, Any],
        event_id: str,
        recorded_at: datetime,
        decision_id: str,
    ) -> PopulationEvent:
        from .models import PopulationEventKind, PopulationReportingPrecision

        return PopulationEvent(
            event_id=event_id,
            flock_id=target["flock_id"],
            kind=PopulationEventKind.REVERSAL,
            quantity=target["quantity"],
            reporting_precision=PopulationReportingPrecision(
                target["reporting_precision"]
            ),
            effective_at=datetime.fromisoformat(
                target["effective_at"].replace("Z", "+00:00")
            )
            if target["effective_at"]
            else None,
            effective_period_start=datetime.fromisoformat(
                target["effective_period_start"].replace("Z", "+00:00")
            )
            if target["effective_period_start"]
            else None,
            effective_period_end=datetime.fromisoformat(
                target["effective_period_end"].replace("Z", "+00:00")
            )
            if target["effective_period_end"]
            else None,
            reporting_date=date.fromisoformat(target["reporting_date"])
            if target["reporting_date"]
            else None,
            reporting_timezone=target["reporting_timezone"],
            recorded_at=recorded_at,
            source_type="correction",
            reason="Approved correction reversal",
            reversal_of_event_id=target["event_id"],
        )

    def _insert_effect(
        self,
        decision_id: str,
        request_id: str,
        effect_kind: str,
        *,
        target_event_id: str | None = None,
        target_revision_id: str | None = None,
        target_transfer_id: str | None = None,
        result_event_id: str | None = None,
        result_revision_id: str | None = None,
        result_transfer_id: str | None = None,
    ) -> None:
        self.connection.execute(
            """INSERT INTO population_correction_effects (
                effect_id, decision_id, request_id, effect_kind, target_event_id,
                target_revision_id, target_transfer_id, result_event_id,
                result_revision_id, result_transfer_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                f"{decision_id}:{effect_kind}:{target_event_id or target_revision_id}",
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

    def _complete_marker(
        self,
        decision_id: str,
        kind: str,
        count: int,
        at: datetime,
        actor_attribution: str,
        command_hash: str,
    ) -> None:
        self.connection.execute(
            """INSERT INTO population_correction_completion_markers (
                decision_id, completed_at, completion_kind, effect_count,
                completion_payload_hash, actor_attribution
            ) VALUES (?, ?, ?, ?, ?, ?)""",
            (decision_id, _dt(at), kind, count, command_hash, actor_attribution),
        )
