"""Add the dormant, additive population persistence foundation.

Correction payload format 1 is an immutable JSON object interpreted by the
completion guard. Event corrections carry exact target, reversal and replacement
IDs plus the replacement event's business fields. Mortality corrections carry
the target aggregate/contribution revision IDs, successor IDs, quantities,
aggregate revision and optional linked event IDs. Transfer corrections carry
the target header and both original leg IDs/reversal IDs; replacement payloads
also carry one new header, both new leg IDs and its source, destination,
quantity and effective time. Root keys are bounded by each completion branch.
System recording timestamps and actor/request provenance are assigned outside
the proposed business payload.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Sequence

from ...population_policy import (
    POLICY_DEFINITION_HASH,
    POLICY_DEFINITION_JSON,
    POLICY_VERSION,
)

VERSION = "0003"
NAME = "add_population_foundation"

_UTC_TIMESTAMP_GLOB = (
    "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T"
    "[0-9][0-9]:[0-9][0-9]:[0-9][0-9]."
    "[0-9][0-9][0-9][0-9][0-9][0-9]Z"
)
_DATE_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
_ACTOR_ATTRIBUTIONS = "'self_reported', 'system', 'imported'"


def _utc_timestamp_check(column: str) -> str:
    return f"length({column}) = 27 AND {column} GLOB '{_UTC_TIMESTAMP_GLOB}'"


def _date_check(column: str) -> str:
    return f"length({column}) = 10 AND {column} GLOB '{_DATE_GLOB}'"


CREATE_TABLE_SQL = (
    f"""
    CREATE TABLE mortality_aggregation_policy_versions (
        policy_version TEXT PRIMARY KEY NOT NULL,
        definition_json TEXT NOT NULL CHECK (
            json_valid(definition_json)
            AND json_type(definition_json, '$') = 'object'
        ),
        definition_hash TEXT NOT NULL CHECK (length(definition_hash) = 64),
        created_at TEXT NOT NULL CHECK ({_utc_timestamp_check("created_at")}),
        UNIQUE (policy_version, definition_hash)
    )
    """,
    f"""
    CREATE TABLE farm_reporting_timezone_history (
        timezone_setting_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(timezone_setting_id)) > 0),
        farm_id INTEGER NOT NULL,
        timezone_name TEXT NOT NULL
            CHECK (length(trim(timezone_name)) > 0),
        effective_from_utc TEXT NOT NULL
            CHECK ({_utc_timestamp_check("effective_from_utc")}),
        recorded_at_utc TEXT NOT NULL
            CHECK ({_utc_timestamp_check("recorded_at_utc")}),
        source_type TEXT NOT NULL CHECK (length(trim(source_type)) > 0),
        source_reference TEXT
            CHECK (source_reference IS NULL OR length(trim(source_reference)) > 0),
        actor_id TEXT
            CHECK (actor_id IS NULL OR length(trim(actor_id)) > 0),
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        UNIQUE (farm_id, effective_from_utc),
        UNIQUE (timezone_setting_id, farm_id),
        FOREIGN KEY (farm_id) REFERENCES farms(id) ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_opening_bases (
        opening_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(opening_id)) > 0),
        flock_id INTEGER NOT NULL UNIQUE,
        timezone_setting_id TEXT NOT NULL,
        opening_population INTEGER NOT NULL CHECK (
            typeof(opening_population) = 'integer' AND opening_population >= 0
        ),
        basis_type TEXT NOT NULL CHECK (
            basis_type IN (
                'new_flock_zero',
                'observed_count',
                'documented_record',
                'legacy_derived'
            )
        ),
        effective_at TEXT NOT NULL CHECK ({_utc_timestamp_check("effective_at")}),
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        source_type TEXT NOT NULL CHECK (length(trim(source_type)) > 0),
        calculation_version TEXT
            CHECK (
                calculation_version IS NULL
                OR length(trim(calculation_version)) > 0
            ),
        evidence_reference TEXT
            CHECK (
                evidence_reference IS NULL
                OR length(trim(evidence_reference)) > 0
            ),
        known_limitations TEXT NOT NULL,
        product_owner_approval_reference TEXT
            CHECK (
                product_owner_approval_reference IS NULL
                OR length(trim(product_owner_approval_reference)) > 0
            ),
        actor_id TEXT CHECK (actor_id IS NULL OR length(trim(actor_id)) > 0),
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        CHECK (
            basis_type <> 'new_flock_zero' OR opening_population = 0
        ),
        CHECK (
            basis_type = 'new_flock_zero'
            OR product_owner_approval_reference IS NOT NULL
        ),
        CHECK (
            basis_type <> 'legacy_derived'
            OR calculation_version IS NOT NULL
        ),
        FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
        FOREIGN KEY (timezone_setting_id)
            REFERENCES farm_reporting_timezone_history(timezone_setting_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE population_opening_basis_sources (
        opening_id TEXT NOT NULL,
        source_kind TEXT NOT NULL CHECK (length(trim(source_kind)) > 0),
        source_record_id_type TEXT NOT NULL
            CHECK (source_record_id_type IN ('integer', 'string')),
        source_record_id TEXT NOT NULL
            CHECK (length(trim(source_record_id)) > 0),
        CHECK (
            source_record_id_type = 'string'
            OR (
                source_record_id NOT GLOB '*[^0-9]*'
                AND substr(source_record_id, 1, 1) <> '0'
                AND CAST(source_record_id AS INTEGER) > 0
                AND CAST(CAST(source_record_id AS INTEGER) AS TEXT) =
                    source_record_id
            )
        ),
        PRIMARY KEY (
            opening_id,
            source_kind,
            source_record_id_type,
            source_record_id
        ),
        FOREIGN KEY (opening_id)
            REFERENCES population_opening_bases(opening_id)
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE daily_mortality_aggregate_revisions (
        revision_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(revision_id)) > 0),
        daily_record_id INTEGER NOT NULL,
        revision_number INTEGER NOT NULL CHECK (
            typeof(revision_number) = 'integer' AND revision_number > 0
        ),
        record_date TEXT NOT NULL CHECK ({_date_check("record_date")}),
        status TEXT NOT NULL
            CHECK (status IN ('reported', 'missing', 'unavailable')),
        reported_mortality INTEGER,
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        source_type TEXT NOT NULL CHECK (length(trim(source_type)) > 0),
        source_reference TEXT
            CHECK (source_reference IS NULL OR length(trim(source_reference)) > 0),
        actor_id TEXT CHECK (actor_id IS NULL OR length(trim(actor_id)) > 0),
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        previous_revision_id TEXT,
        reporting_timezone TEXT
            CHECK (
                reporting_timezone IS NULL
                OR length(trim(reporting_timezone)) > 0
            ),
        reporting_period_start TEXT
            CHECK (
                reporting_period_start IS NULL
                OR {_utc_timestamp_check("reporting_period_start")}
            ),
        reporting_period_end TEXT
            CHECK (
                reporting_period_end IS NULL
                OR {_utc_timestamp_check("reporting_period_end")}
            ),
        aggregation_policy_version TEXT NOT NULL
            DEFAULT '{POLICY_VERSION}',
        aggregation_policy_hash TEXT NOT NULL
            DEFAULT '{POLICY_DEFINITION_HASH}',
        membership_manifest_hash TEXT NOT NULL DEFAULT
            '4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945',
        UNIQUE (daily_record_id, revision_id),
        UNIQUE (daily_record_id, revision_number),
        CHECK (
            (
                status = 'reported'
                AND typeof(reported_mortality) = 'integer'
                AND reported_mortality >= 0
            )
            OR (
                status IN ('missing', 'unavailable')
                AND reported_mortality IS NULL
            )
        ),
        CHECK (
            (revision_number = 1 AND previous_revision_id IS NULL)
            OR (revision_number > 1 AND previous_revision_id IS NOT NULL)
        ),
        CHECK (
            (reporting_period_start IS NULL AND reporting_period_end IS NULL)
            OR (
                reporting_period_start IS NOT NULL
                AND reporting_period_end IS NOT NULL
                AND reporting_timezone IS NOT NULL
                AND reporting_period_start < reporting_period_end
            )
        ),
        FOREIGN KEY (daily_record_id)
            REFERENCES daily_records(id) ON DELETE RESTRICT,
        FOREIGN KEY (daily_record_id, previous_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(
                daily_record_id, revision_id
            )
            ON DELETE RESTRICT,
        FOREIGN KEY (aggregation_policy_version, aggregation_policy_hash)
            REFERENCES mortality_aggregation_policy_versions(
                policy_version, definition_hash
            ) ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE daily_record_mortality_current (
        daily_record_id INTEGER PRIMARY KEY NOT NULL,
        revision_id TEXT NOT NULL,
        FOREIGN KEY (daily_record_id)
            REFERENCES daily_records(id) ON DELETE RESTRICT,
        FOREIGN KEY (daily_record_id, revision_id)
            REFERENCES daily_mortality_aggregate_revisions(
                daily_record_id, revision_id
            )
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_transfers (
        transfer_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(transfer_id)) > 0),
        source_flock_id INTEGER NOT NULL,
        destination_flock_id INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK (
            typeof(quantity) = 'integer' AND quantity > 0
        ),
        effective_at TEXT NOT NULL CHECK ({_utc_timestamp_check("effective_at")}),
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        source_type TEXT NOT NULL CHECK (length(trim(source_type)) > 0),
        source_reference TEXT
            CHECK (source_reference IS NULL OR length(trim(source_reference)) > 0),
        counterparty_reference TEXT
            CHECK (
                counterparty_reference IS NULL
                OR length(trim(counterparty_reference)) > 0
            ),
        idempotency_scope TEXT,
        idempotency_key TEXT,
        payload_hash TEXT,
        correction_decision_id TEXT,
        CHECK (source_flock_id <> destination_flock_id),
        CHECK (
            (
                idempotency_scope IS NULL
                AND idempotency_key IS NULL
                AND payload_hash IS NULL
            )
            OR (
                idempotency_scope IS NOT NULL
                AND length(trim(idempotency_scope)) > 0
                AND idempotency_key IS NOT NULL
                AND length(trim(idempotency_key)) > 0
                AND payload_hash IS NOT NULL
                AND length(payload_hash) = 64
                AND payload_hash NOT GLOB '*[^0-9a-f]*'
            )
        ),
        UNIQUE (idempotency_scope, idempotency_key),
        FOREIGN KEY (source_flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
        FOREIGN KEY (destination_flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
        FOREIGN KEY (correction_decision_id)
            REFERENCES population_correction_decisions(decision_id)
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_events (
        event_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(event_id)) > 0),
        flock_id INTEGER NOT NULL,
        event_kind TEXT NOT NULL CHECK (
            event_kind IN (
                'initial_placement',
                'transfer_in',
                'transfer_out',
                'mortality',
                'culling',
                'sale',
                'other_removal',
                'reconciliation_adjustment',
                'reversal'
            )
        ),
        quantity INTEGER NOT NULL CHECK (
            typeof(quantity) = 'integer' AND quantity > 0
        ),
        reporting_precision TEXT NOT NULL CHECK (
            reporting_precision IN ('exact_instant', 'reporting_period')
        ),
        effective_at TEXT
            CHECK (effective_at IS NULL OR {_utc_timestamp_check("effective_at")}),
        effective_period_start TEXT
            CHECK (
                effective_period_start IS NULL
                OR {_utc_timestamp_check("effective_period_start")}
            ),
        effective_period_end TEXT
            CHECK (
                effective_period_end IS NULL
                OR {_utc_timestamp_check("effective_period_end")}
            ),
        reporting_date TEXT
            CHECK (reporting_date IS NULL OR {_date_check("reporting_date")}),
        reporting_timezone TEXT
            CHECK (
                reporting_timezone IS NULL
                OR length(trim(reporting_timezone)) > 0
            ),
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        source_type TEXT NOT NULL CHECK (length(trim(source_type)) > 0),
        source_reference TEXT
            CHECK (source_reference IS NULL OR length(trim(source_reference)) > 0),
        actor_id TEXT CHECK (actor_id IS NULL OR length(trim(actor_id)) > 0),
        actor_attribution TEXT
            CHECK (
                actor_attribution IS NULL
                OR actor_attribution IN ({_ACTOR_ATTRIBUTIONS})
            ),
        adjustment_direction TEXT
            CHECK (
                adjustment_direction IS NULL
                OR adjustment_direction IN ('increase', 'decrease')
            ),
        reason TEXT CHECK (reason IS NULL OR length(trim(reason)) > 0),
        daily_record_id INTEGER,
        mortality_revision_id TEXT,
        transfer_id TEXT,
        counterparty_flock_id INTEGER,
        correction_decision_id TEXT,
        reversal_of_event_id TEXT UNIQUE,
        idempotency_scope TEXT,
        idempotency_key TEXT,
        payload_hash TEXT,
        ledger_origin TEXT NOT NULL DEFAULT 'legacy_0003'
            CHECK (ledger_origin IN ('canonical', 'legacy_0003')),
        canonical_contribution_revision_id TEXT,
        canonical_aggregate_revision_id TEXT,
        UNIQUE (event_id, flock_id),
        UNIQUE (idempotency_scope, idempotency_key),
        CHECK (
            (
                reporting_precision = 'exact_instant'
                AND effective_at IS NOT NULL
                AND effective_period_start IS NULL
                AND effective_period_end IS NULL
                AND reporting_date IS NULL
                AND reporting_timezone IS NULL
            )
            OR (
                reporting_precision = 'reporting_period'
                AND effective_at IS NULL
                AND effective_period_start IS NOT NULL
                AND effective_period_end IS NOT NULL
                AND effective_period_start < effective_period_end
                AND reporting_date IS NOT NULL
                AND reporting_timezone IS NOT NULL
            )
        ),
        CHECK (
            (
                (event_kind IN ('transfer_in', 'transfer_out'))
                AND transfer_id IS NOT NULL
                AND counterparty_flock_id IS NOT NULL
                AND counterparty_flock_id <> flock_id
                AND reporting_precision = 'exact_instant'
            )
            OR (
                event_kind NOT IN ('transfer_in', 'transfer_out')
                AND transfer_id IS NULL
                AND counterparty_flock_id IS NULL
            )
        ),
        CHECK (
            (
                (daily_record_id IS NULL AND mortality_revision_id IS NULL)
                OR (
                    daily_record_id IS NOT NULL
                    AND mortality_revision_id IS NOT NULL
                    AND event_kind = 'mortality'
                    AND reporting_precision = 'reporting_period'
                )
            )
        ),
        CHECK (
            (
                event_kind = 'reconciliation_adjustment'
                AND adjustment_direction IS NOT NULL
            )
            OR (
                event_kind <> 'reconciliation_adjustment'
                AND adjustment_direction IS NULL
            )
        ),
        CHECK (
            event_kind NOT IN ('culling', 'other_removal', 'reconciliation_adjustment')
            OR reason IS NOT NULL
        ),
        CHECK (
            (event_kind = 'reversal' AND reversal_of_event_id IS NOT NULL)
            OR (event_kind <> 'reversal' AND reversal_of_event_id IS NULL)
        ),
        CHECK (
            (
                idempotency_scope IS NULL
                AND idempotency_key IS NULL
                AND payload_hash IS NULL
            )
            OR (
                idempotency_scope IS NOT NULL
                AND length(trim(idempotency_scope)) > 0
                AND idempotency_key IS NOT NULL
                AND length(trim(idempotency_key)) > 0
                AND payload_hash IS NOT NULL
                AND length(payload_hash) = 64
                AND payload_hash NOT GLOB '*[^0-9a-f]*'
            )
        ),
        FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE RESTRICT,
        FOREIGN KEY (counterparty_flock_id)
            REFERENCES flocks(id) ON DELETE RESTRICT,
        FOREIGN KEY (transfer_id)
            REFERENCES population_transfers(transfer_id) ON DELETE RESTRICT,
        FOREIGN KEY (daily_record_id, flock_id)
            REFERENCES daily_records(id, flock_id) ON DELETE RESTRICT,
        FOREIGN KEY (daily_record_id, mortality_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(
                daily_record_id, revision_id
            )
            ON DELETE RESTRICT,
        FOREIGN KEY (correction_decision_id)
            REFERENCES population_correction_decisions(decision_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (reversal_of_event_id, flock_id)
            REFERENCES population_events(event_id, flock_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (canonical_contribution_revision_id)
            REFERENCES daily_mortality_contribution_revisions(revision_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (canonical_aggregate_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(revision_id)
            ON DELETE RESTRICT,
        CHECK (
            (
                ledger_origin = 'canonical'
                AND event_kind = 'mortality'
                AND canonical_contribution_revision_id IS NOT NULL
                AND canonical_aggregate_revision_id IS NOT NULL
            )
            OR (
                ledger_origin = 'legacy_0003'
                AND canonical_contribution_revision_id IS NULL
                AND canonical_aggregate_revision_id IS NULL
            )
            OR (
                ledger_origin = 'canonical'
                AND event_kind <> 'mortality'
                AND canonical_contribution_revision_id IS NULL
                AND canonical_aggregate_revision_id IS NULL
            )
        )
    )
    """,
    """
    CREATE TABLE population_transfer_postings (
        transfer_id TEXT PRIMARY KEY NOT NULL,
        posted_at TEXT NOT NULL CHECK (
            length(posted_at) = 27
            AND posted_at GLOB
                '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T'
                || '[0-9][0-9]:[0-9][0-9]:[0-9][0-9].'
                || '[0-9][0-9][0-9][0-9][0-9][0-9]Z'
        ),
        posted_by_actor_id TEXT
            CHECK (
                posted_by_actor_id IS NULL
                OR length(trim(posted_by_actor_id)) > 0
            ),
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ('self_reported', 'system', 'imported')),
        FOREIGN KEY (transfer_id)
            REFERENCES population_transfers(transfer_id) ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_count_observations (
        observation_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(observation_id)) > 0),
        flock_id INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('observed', 'estimated', 'missing', 'unavailable', 'invalid')
        ),
        count INTEGER,
        observed_at TEXT
            CHECK (observed_at IS NULL OR {_utc_timestamp_check("observed_at")}),
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        source_type TEXT NOT NULL CHECK (length(trim(source_type)) > 0),
        method TEXT NOT NULL CHECK (length(trim(method)) > 0),
        reporting_date TEXT
            CHECK (reporting_date IS NULL OR {_date_check("reporting_date")}),
        reporting_timezone TEXT
            CHECK (
                reporting_timezone IS NULL
                OR length(trim(reporting_timezone)) > 0
            ),
        source_reference TEXT
            CHECK (source_reference IS NULL OR length(trim(source_reference)) > 0),
        actor_id TEXT CHECK (actor_id IS NULL OR length(trim(actor_id)) > 0),
        actor_attribution TEXT
            CHECK (
                actor_attribution IS NULL
                OR actor_attribution IN ({_ACTOR_ATTRIBUTIONS})
            ),
        coverage_limitations TEXT NOT NULL,
        evidence_reference TEXT
            CHECK (
                evidence_reference IS NULL
                OR length(trim(evidence_reference)) > 0
            ),
        notes TEXT,
        CHECK (
            (
                status IN ('observed', 'estimated')
                AND typeof(count) = 'integer'
                AND count >= 0
                AND observed_at IS NOT NULL
            )
            OR (
                status IN ('missing', 'unavailable')
                AND count IS NULL
            )
            OR (
                status = 'invalid'
                AND (
                    count IS NULL
                    OR (typeof(count) = 'integer' AND count >= 0)
                )
            )
        ),
        CHECK (
            (reporting_date IS NULL AND reporting_timezone IS NULL)
            OR (reporting_date IS NOT NULL AND reporting_timezone IS NOT NULL)
        ),
        FOREIGN KEY (flock_id) REFERENCES flocks(id) ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_correction_requests (
        request_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(request_id)) > 0),
        target_population_event_id TEXT,
        target_transfer_id TEXT,
        target_mortality_revision_id TEXT,
        target_snapshot TEXT NOT NULL
            CHECK (length(trim(target_snapshot)) > 0),
        proposed_payload TEXT NOT NULL
            CHECK (
                length(trim(proposed_payload)) > 0
                AND json_valid(proposed_payload)
                AND json_type(proposed_payload, '$') = 'object'
            ),
        payload_format_version INTEGER NOT NULL CHECK (
            typeof(payload_format_version) = 'integer'
            AND payload_format_version = 1
        ),
        correction_reason TEXT NOT NULL
            CHECK (length(trim(correction_reason)) > 0),
        requested_by_actor_id TEXT
            CHECK (
                requested_by_actor_id IS NULL
                OR length(trim(requested_by_actor_id)) > 0
            ),
        requester_attribution TEXT NOT NULL
            CHECK (requester_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        requested_at TEXT NOT NULL CHECK ({_utc_timestamp_check("requested_at")}),
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        idempotency_scope TEXT,
        idempotency_key TEXT,
        payload_hash TEXT,
        CHECK (
            (
                (target_population_event_id IS NOT NULL)
                + (target_transfer_id IS NOT NULL)
                + (target_mortality_revision_id IS NOT NULL)
            ) = 1
        ),
        CHECK (
            (
                idempotency_scope IS NULL
                AND idempotency_key IS NULL
                AND payload_hash IS NULL
            )
            OR (
                idempotency_scope IS NOT NULL
                AND length(trim(idempotency_scope)) > 0
                AND idempotency_key IS NOT NULL
                AND length(trim(idempotency_key)) > 0
                AND payload_hash IS NOT NULL
                AND length(payload_hash) = 64
                AND payload_hash NOT GLOB '*[^0-9a-f]*'
            )
        ),
        UNIQUE (idempotency_scope, idempotency_key),
        FOREIGN KEY (target_population_event_id)
            REFERENCES population_events(event_id) ON DELETE RESTRICT,
        FOREIGN KEY (target_transfer_id)
            REFERENCES population_transfers(transfer_id) ON DELETE RESTRICT,
        FOREIGN KEY (target_mortality_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(revision_id)
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_correction_decisions (
        decision_id TEXT PRIMARY KEY NOT NULL
            CHECK (length(trim(decision_id)) > 0),
        request_id TEXT NOT NULL UNIQUE,
        outcome TEXT NOT NULL
            CHECK (outcome IN ('approved', 'rejected', 'invalidated')),
        decision_reason TEXT NOT NULL
            CHECK (length(trim(decision_reason)) > 0),
        decided_by_actor_id TEXT
            CHECK (
                decided_by_actor_id IS NULL
                OR length(trim(decided_by_actor_id)) > 0
            ),
        decider_attribution TEXT NOT NULL
            CHECK (decider_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        decision_at TEXT NOT NULL CHECK ({_utc_timestamp_check("decision_at")}),
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        old_mortality_revision_id TEXT,
        new_mortality_revision_id TEXT,
        CHECK (
            outcome = 'approved' OR new_mortality_revision_id IS NULL
        ),
        FOREIGN KEY (request_id)
            REFERENCES population_correction_requests(request_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (old_mortality_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(revision_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (new_mortality_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(revision_id)
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE daily_mortality_contributions (
        contribution_id TEXT PRIMARY KEY NOT NULL,
        daily_record_id INTEGER NOT NULL,
        source_namespace TEXT NOT NULL CHECK (length(trim(source_namespace)) > 0),
        source_reference TEXT,
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        actor_id TEXT,
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        idempotency_scope TEXT,
        idempotency_key TEXT,
        payload_hash TEXT,
        UNIQUE (daily_record_id, contribution_id),
        UNIQUE (idempotency_scope, idempotency_key),
        FOREIGN KEY (daily_record_id)
            REFERENCES daily_records(id) ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE daily_mortality_contribution_revisions (
        revision_id TEXT PRIMARY KEY NOT NULL,
        contribution_id TEXT NOT NULL,
        daily_record_id INTEGER NOT NULL,
        revision_number INTEGER NOT NULL
            CHECK (typeof(revision_number) = 'integer' AND revision_number > 0),
        status TEXT NOT NULL
            CHECK (status IN ('reported', 'missing', 'unavailable')),
        reported_quantity INTEGER,
        recorded_at TEXT NOT NULL CHECK ({_utc_timestamp_check("recorded_at")}),
        source_reference TEXT,
        actor_id TEXT,
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        previous_revision_id TEXT,
        correction_decision_id TEXT,
        UNIQUE (daily_record_id, revision_id),
        UNIQUE (contribution_id, revision_number),
        UNIQUE (previous_revision_id),
        CHECK (
            (
                status = 'reported'
                AND typeof(reported_quantity) = 'integer'
                AND reported_quantity >= 0
            )
            OR (
                status IN ('missing', 'unavailable')
                AND reported_quantity IS NULL
            )
        ),
        FOREIGN KEY (daily_record_id, contribution_id)
            REFERENCES daily_mortality_contributions(
                daily_record_id, contribution_id
            )
            ON DELETE RESTRICT,
        FOREIGN KEY (correction_decision_id)
            REFERENCES population_correction_decisions(decision_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE daily_mortality_contribution_current (
        contribution_id TEXT PRIMARY KEY NOT NULL,
        daily_record_id INTEGER NOT NULL,
        revision_id TEXT NOT NULL,
        FOREIGN KEY (contribution_id)
            REFERENCES daily_mortality_contributions(contribution_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (revision_id)
            REFERENCES daily_mortality_contribution_revisions(revision_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE daily_mortality_aggregate_memberships (
        daily_record_id INTEGER NOT NULL,
        aggregate_revision_id TEXT NOT NULL,
        contribution_revision_id TEXT NOT NULL,
        disposition TEXT NOT NULL
            CHECK (
                disposition IN (
                    'additive',
                    'corroborating',
                    'overlapping',
                    'excluded',
                    'superseded',
                    'pending'
                )
            ),
        PRIMARY KEY (aggregate_revision_id, contribution_revision_id),
        FOREIGN KEY (daily_record_id, aggregate_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(
                daily_record_id, revision_id
            )
            ON DELETE RESTRICT,
        FOREIGN KEY (daily_record_id, contribution_revision_id)
            REFERENCES daily_mortality_contribution_revisions(
                daily_record_id, revision_id
            )
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE ledger_daily_record_keys (
        flock_id INTEGER NOT NULL,
        farm_local_reporting_date TEXT NOT NULL
            CHECK ({_date_check("farm_local_reporting_date")}),
        daily_record_id INTEGER NOT NULL,
        timezone_setting_id TEXT NOT NULL,
        PRIMARY KEY (flock_id, farm_local_reporting_date),
        UNIQUE (daily_record_id, flock_id),
        FOREIGN KEY (daily_record_id, flock_id)
            REFERENCES daily_records(id, flock_id) ON DELETE RESTRICT,
        FOREIGN KEY (timezone_setting_id)
            REFERENCES farm_reporting_timezone_history(timezone_setting_id)
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE population_correction_effects (
        effect_id TEXT PRIMARY KEY NOT NULL,
        decision_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        effect_kind TEXT NOT NULL
            CHECK (
                effect_kind IN (
                    'event_reversal',
                    'event_replacement',
                    'contribution_revision',
                    'transfer_reversal',
                    'transfer_replacement'
                )
            ),
        target_event_id TEXT,
        target_revision_id TEXT,
        target_transfer_id TEXT,
        result_event_id TEXT,
        result_revision_id TEXT,
        result_transfer_id TEXT,
        CHECK (
            (
                target_event_id IS NOT NULL
                AND target_revision_id IS NULL
                AND target_transfer_id IS NULL
            )
            OR (
                target_revision_id IS NOT NULL
                AND target_event_id IS NULL
                AND target_transfer_id IS NULL
            )
            OR (
                target_event_id IS NOT NULL
                AND target_revision_id IS NULL
                AND target_transfer_id IS NOT NULL
            )
        ),
        CHECK (
            effect_kind NOT IN ('transfer_reversal', 'transfer_replacement')
            OR (
                target_transfer_id IS NOT NULL
                AND target_event_id IS NOT NULL
                AND target_revision_id IS NULL
            )
        ),
        FOREIGN KEY (decision_id)
            REFERENCES population_correction_decisions(decision_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (request_id)
            REFERENCES population_correction_requests(request_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (target_event_id)
            REFERENCES population_events(event_id) ON DELETE RESTRICT,
        FOREIGN KEY (target_revision_id)
            REFERENCES daily_mortality_contribution_revisions(revision_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (target_transfer_id)
            REFERENCES population_transfers(transfer_id) ON DELETE RESTRICT,
        FOREIGN KEY (result_event_id)
            REFERENCES population_events(event_id) ON DELETE RESTRICT,
        FOREIGN KEY (result_revision_id)
            REFERENCES daily_mortality_contribution_revisions(revision_id)
            ON DELETE RESTRICT,
        FOREIGN KEY (result_transfer_id)
            REFERENCES population_transfers(transfer_id) ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_correction_completion_markers (
        decision_id TEXT PRIMARY KEY NOT NULL,
        completed_at TEXT NOT NULL CHECK ({_utc_timestamp_check("completed_at")}),
        completion_kind TEXT NOT NULL
            CHECK (
                completion_kind IN (
                    'event_correction',
                    'mortality_correction',
                    'transfer_cancellation',
                    'transfer_replacement'
                )
            ),
        effect_count INTEGER NOT NULL
            CHECK (typeof(effect_count) = 'integer' AND effect_count > 0),
        completion_payload_hash TEXT NOT NULL DEFAULT
            '44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a'
            CHECK (length(completion_payload_hash) = 64),
        actor_id TEXT,
        actor_attribution TEXT NOT NULL
            CHECK (actor_attribution IN ({_ACTOR_ATTRIBUTIONS})),
        FOREIGN KEY (decision_id)
            REFERENCES population_correction_decisions(decision_id)
            ON DELETE RESTRICT
    )
    """,
    f"""
    CREATE TABLE population_projection_write_intents (
        intent_id TEXT PRIMARY KEY NOT NULL,
        daily_record_id INTEGER NOT NULL,
        aggregate_revision_id TEXT NOT NULL,
        expected_old_mortality INTEGER NOT NULL
            CHECK (typeof(expected_old_mortality) = 'integer'
                   AND expected_old_mortality >= 0),
        expected_mortality INTEGER NOT NULL
            CHECK (typeof(expected_mortality) = 'integer' AND expected_mortality >= 0),
        status TEXT NOT NULL
            CHECK (status IN ('pending', 'consumed', 'invalidated')),
        invalidated_at TEXT CHECK (
            invalidated_at IS NULL OR {_utc_timestamp_check("invalidated_at")}
        ),
        invalidation_reason TEXT CHECK (
            invalidation_reason IS NULL OR length(trim(invalidation_reason)) > 0
        ),
        created_at TEXT NOT NULL CHECK ({_utc_timestamp_check("created_at")}),
        UNIQUE (intent_id, daily_record_id),
        CHECK (
            (status = 'invalidated'
             AND invalidated_at IS NOT NULL
             AND invalidation_reason IS NOT NULL)
            OR (status <> 'invalidated'
                AND invalidated_at IS NULL
                AND invalidation_reason IS NULL)
        ),
        FOREIGN KEY (daily_record_id)
            REFERENCES daily_records(id) ON DELETE RESTRICT,
        FOREIGN KEY (daily_record_id, aggregate_revision_id)
            REFERENCES daily_mortality_aggregate_revisions(
                daily_record_id, revision_id
            )
            ON DELETE RESTRICT
    )
    """,
    """
    CREATE TABLE population_projection_write_intent_current (
        daily_record_id INTEGER PRIMARY KEY NOT NULL,
        intent_id TEXT NOT NULL UNIQUE,
        FOREIGN KEY (daily_record_id)
            REFERENCES daily_records(id) ON DELETE RESTRICT,
        FOREIGN KEY (intent_id, daily_record_id)
            REFERENCES population_projection_write_intents(
                intent_id, daily_record_id
            ) ON DELETE RESTRICT
    )
    """,
)

CREATE_INDEX_SQL = (
    """
    CREATE UNIQUE INDEX ux_population_projection_one_pending_per_record
        ON population_projection_write_intents (daily_record_id)
        WHERE status = 'pending'
    """,
    """
    CREATE INDEX ix_population_opening_bases_flock_effective
        ON population_opening_bases (flock_id, effective_at)
    """,
    """
    CREATE INDEX ix_population_opening_basis_sources_record
        ON population_opening_basis_sources (
            source_kind, source_record_id_type, source_record_id
        )
    """,
    """
    CREATE UNIQUE INDEX uq_daily_record_mortality_revision_root
        ON daily_mortality_aggregate_revisions (daily_record_id)
        WHERE previous_revision_id IS NULL
    """,
    """
    CREATE UNIQUE INDEX uq_daily_record_mortality_revision_successor
        ON daily_mortality_aggregate_revisions (previous_revision_id)
        WHERE previous_revision_id IS NOT NULL
    """,
    """
    CREATE INDEX ix_daily_mortality_aggregate_revisions_previous
        ON daily_mortality_aggregate_revisions (
            daily_record_id, previous_revision_id
        )
    """,
    """
    CREATE INDEX ix_population_transfers_source_effective
        ON population_transfers (source_flock_id, effective_at)
    """,
    """
    CREATE INDEX ix_population_transfers_destination_effective
        ON population_transfers (destination_flock_id, effective_at)
    """,
    """
    CREATE INDEX ix_population_events_flock_effective
        ON population_events (flock_id, effective_at, event_id)
    """,
    """
    CREATE INDEX ix_population_events_flock_recorded
        ON population_events (flock_id, recorded_at)
    """,
    """
    CREATE INDEX ix_population_events_flock_period_end
        ON population_events (flock_id, effective_period_end)
        WHERE effective_period_end IS NOT NULL
    """,
    """
    CREATE INDEX ix_population_events_correction_decision
        ON population_events (correction_decision_id)
        WHERE correction_decision_id IS NOT NULL
    """,
    """
    CREATE UNIQUE INDEX uq_population_events_transfer_kind
        ON population_events (transfer_id, event_kind)
        WHERE transfer_id IS NOT NULL
          AND event_kind IN ('transfer_out', 'transfer_in')
    """,
    """
    CREATE UNIQUE INDEX uq_population_events_mortality_source
        ON population_events (canonical_contribution_revision_id)
        WHERE ledger_origin = 'canonical'
          AND canonical_contribution_revision_id IS NOT NULL
          AND event_kind = 'mortality'
    """,
    """
    CREATE UNIQUE INDEX uq_population_events_legacy_mortality_source
        ON population_events (daily_record_id, mortality_revision_id)
        WHERE ledger_origin = 'legacy_0003'
          AND daily_record_id IS NOT NULL
          AND mortality_revision_id IS NOT NULL
          AND event_kind = 'mortality'
    """,
    """
    CREATE INDEX ix_population_count_observations_flock_observed
        ON population_count_observations (flock_id, observed_at)
    """,
    """
    CREATE INDEX ix_population_count_observations_flock_reporting_date
        ON population_count_observations (flock_id, reporting_date)
    """,
    """
    CREATE INDEX ix_population_correction_requests_event_target
        ON population_correction_requests (target_population_event_id, requested_at)
        WHERE target_population_event_id IS NOT NULL
    """,
    """
    CREATE INDEX ix_population_correction_requests_transfer_target
        ON population_correction_requests (target_transfer_id, requested_at)
        WHERE target_transfer_id IS NOT NULL
    """,
    """
    CREATE INDEX ix_population_correction_requests_revision_target
        ON population_correction_requests (
            target_mortality_revision_id, requested_at
        )
        WHERE target_mortality_revision_id IS NOT NULL
    """,
    """
    CREATE INDEX ix_population_correction_decisions_outcome_recorded
        ON population_correction_decisions (outcome, recorded_at)
    """,
)

SEED_POLICY_SQL = f"""
INSERT INTO mortality_aggregation_policy_versions (
    policy_version, definition_json, definition_hash, created_at
) VALUES (
    '{POLICY_VERSION}', '{POLICY_DEFINITION_JSON}',
    '{POLICY_DEFINITION_HASH}', '2026-12-13T00:00:00.000000Z'
)
"""


def _identity_collision(
    table_name: str,
    columns: Sequence[str],
    condition: str | None = None,
) -> str:
    not_null = " AND ".join(f"NEW.{column} IS NOT NULL" for column in columns)
    matches = " AND ".join(f"existing.{column} = NEW.{column}" for column in columns)
    predicate = (
        f"({not_null} AND EXISTS (SELECT 1 FROM {table_name} AS existing "
        f"WHERE {matches}))"
    )
    if condition is not None:
        predicate = f"({condition} AND {predicate})"
    return predicate


def _append_only_triggers(
    table_name: str,
    identity_columns: Sequence[tuple[Sequence[str], str | None]],
    *,
    mutable: bool = False,
) -> tuple[str, ...]:
    for index, rule in enumerate(identity_columns):
        if (
            not isinstance(rule, tuple)
            or len(rule) != 2
            or isinstance(rule[0], str)
            or not isinstance(rule[0], Sequence)
            or not rule[0]
            or any(not isinstance(column, str) or not column for column in rule[0])
            or (rule[1] is not None and not isinstance(rule[1], str))
            or rule[1] == ""
        ):
            raise ValueError(
                f"Invalid append-only identity rule {index} for {table_name}; "
                "expected (non-empty column sequence, optional SQL condition)."
            )
    prefix = table_name
    triggers = []
    if not mutable:
        triggers.append(
            f"""
            CREATE TRIGGER trg_{prefix}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
                SELECT RAISE(ABORT, '{table_name} are append-only');
            END
            """
        )
    triggers.append(
        f"""
        CREATE TRIGGER trg_{prefix}_no_delete
        BEFORE DELETE ON {table_name}
        BEGIN
            SELECT RAISE(ABORT, '{table_name} are append-only');
        END
        """
    )
    collisions = " OR ".join(
        _identity_collision(table_name, columns, condition)
        for columns, condition in identity_columns
    )
    triggers.append(
        f"""
        CREATE TRIGGER trg_{prefix}_no_replace
        BEFORE INSERT ON {table_name}
        WHEN {collisions}
        BEGIN
            SELECT RAISE(ABORT, '{table_name} are append-only');
        END
        """
    )
    return tuple(triggers)


APPEND_ONLY_IDENTITIES = (
    (
        "mortality_aggregation_policy_versions",
        ((("policy_version",), None),),
    ),
    (
        "farm_reporting_timezone_history",
        (
            (("timezone_setting_id",), None),
            (("farm_id", "effective_from_utc"), None),
        ),
    ),
    ("population_opening_bases", ((("opening_id",), None), (("flock_id",), None))),
    (
        "population_opening_basis_sources",
        (
            (
                (
                    "opening_id",
                    "source_kind",
                    "source_record_id_type",
                    "source_record_id",
                ),
                None,
            ),
        ),
    ),
    (
        "daily_mortality_aggregate_revisions",
        (
            (("revision_id",), None),
            (("daily_record_id", "revision_number"), None),
            (("previous_revision_id",), None),
            (("daily_record_id",), "NEW.previous_revision_id IS NULL"),
        ),
    ),
    ("daily_record_mortality_current", ((("daily_record_id",), None),)),
    (
        "population_transfers",
        (
            (("transfer_id",), None),
            (("idempotency_scope", "idempotency_key"), None),
        ),
    ),
    (
        "population_events",
        (
            (("event_id",), None),
            (
                ("daily_record_id", "mortality_revision_id"),
                "NEW.daily_record_id IS NOT NULL "
                "AND NEW.mortality_revision_id IS NOT NULL "
                "AND NEW.event_kind = 'mortality'",
            ),
            (
                ("transfer_id", "event_kind"),
                "NEW.transfer_id IS NOT NULL "
                "AND NEW.event_kind IN ('transfer_out', 'transfer_in')",
            ),
            (("reversal_of_event_id",), None),
            (("idempotency_scope", "idempotency_key"), None),
        ),
    ),
    ("population_transfer_postings", ((("transfer_id",), None),)),
    ("population_count_observations", ((("observation_id",), None),)),
    (
        "population_correction_requests",
        (
            (("request_id",), None),
            (("idempotency_scope", "idempotency_key"), None),
        ),
    ),
    (
        "population_correction_decisions",
        ((("decision_id",), None), (("request_id",), None)),
    ),
    (
        "daily_mortality_contributions",
        ((("contribution_id",), None),),
    ),
    (
        "daily_mortality_contribution_revisions",
        (
            (("revision_id",), None),
            (("contribution_id", "revision_number"), None),
            (("previous_revision_id",), None),
        ),
    ),
    (
        "daily_mortality_contribution_current",
        ((("contribution_id",), None),),
    ),
    (
        "daily_mortality_aggregate_memberships",
        ((("aggregate_revision_id", "contribution_revision_id"), None),),
    ),
    (
        "ledger_daily_record_keys",
        ((("flock_id", "farm_local_reporting_date"), None),),
    ),
    (
        "population_correction_effects",
        (
            (("effect_id",), None),
            (("decision_id", "effect_kind", "target_event_id"), None),
            (("decision_id", "effect_kind", "target_revision_id"), None),
            (("decision_id", "effect_kind", "result_event_id"), None),
        ),
    ),
    (
        "population_correction_completion_markers",
        ((("decision_id",), None),),
    ),
    (
        "population_projection_write_intents",
        ((("intent_id",), None),),
    ),
)

APPEND_ONLY_TRIGGER_SQL = tuple(
    trigger_sql
    for table_name, identities in APPEND_ONLY_IDENTITIES
    for trigger_sql in _append_only_triggers(
        table_name,
        identities,
        mutable=table_name
        in {
            "daily_record_mortality_current",
            "daily_mortality_contribution_current",
            "population_projection_write_intents",
        },
    )
)

CREATE_INTEGRITY_TRIGGER_SQL = (
    f"""
    CREATE TRIGGER trg_mortality_aggregation_policy_insert_guard
    BEFORE INSERT ON mortality_aggregation_policy_versions
    WHEN NEW.policy_version <> '{POLICY_VERSION}'
      OR NEW.definition_json <> '{POLICY_DEFINITION_JSON}'
      OR NEW.definition_hash <> '{POLICY_DEFINITION_HASH}'
      OR EXISTS (
          SELECT 1 FROM mortality_aggregation_policy_versions
          WHERE policy_version = NEW.policy_version
      )
    BEGIN
        SELECT RAISE(ABORT, 'unsupported or duplicate mortality policy version');
    END
    """,
    """
    CREATE TRIGGER trg_population_opening_bases_timezone_guard
    BEFORE INSERT ON population_opening_bases
    WHEN NOT EXISTS (
        SELECT 1
        FROM flocks AS flock
        JOIN farm_reporting_timezone_history AS setting
          ON setting.timezone_setting_id = NEW.timezone_setting_id
         AND setting.farm_id = flock.farm_id
        WHERE flock.id = NEW.flock_id
          AND setting.effective_from_utc <= NEW.effective_at
          AND setting.effective_from_utc = (
              SELECT MAX(latest.effective_from_utc)
              FROM farm_reporting_timezone_history AS latest
              WHERE latest.farm_id = flock.farm_id
                AND latest.effective_from_utc <= NEW.effective_at
          )
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'opening basis requires the farm timezone effective at activation'
        );
    END
    """,
    """
    CREATE TRIGGER trg_daily_mortality_aggregate_revisions_insert_guard
    BEFORE INSERT ON daily_mortality_aggregate_revisions
    WHEN NEW.status <> 'reported'
      OR NOT EXISTS (
          SELECT 1 FROM daily_records AS record
          WHERE record.id = NEW.daily_record_id
            AND record.record_date = NEW.record_date
      )
      OR (
          NEW.revision_number = 1
          AND EXISTS (
              SELECT 1 FROM daily_mortality_aggregate_revisions
              WHERE daily_record_id = NEW.daily_record_id
          )
      )
      OR (
          NEW.revision_number > 1
          AND NOT EXISTS (
              SELECT 1
              FROM daily_mortality_aggregate_revisions AS previous
              WHERE previous.daily_record_id = NEW.daily_record_id
                AND previous.revision_id = NEW.previous_revision_id
                AND previous.revision_number = NEW.revision_number - 1
                AND NOT EXISTS (
                    SELECT 1
                    FROM daily_mortality_aggregate_revisions AS successor
                    WHERE successor.previous_revision_id = previous.revision_id
                )
          )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'mortality revision is gated or does not append to its daily-record chain'
        );
    END
    """,
    """
    CREATE TRIGGER trg_daily_record_mortality_current_insert_guard
    BEFORE INSERT ON daily_record_mortality_current
    WHEN NOT EXISTS (
        SELECT 1
        FROM daily_mortality_aggregate_revisions AS revision
        JOIN daily_records AS record
          ON record.id = revision.daily_record_id
        WHERE revision.daily_record_id = NEW.daily_record_id
          AND revision.revision_id = NEW.revision_id
          AND revision.revision_number = 1
          AND revision.status = 'reported'
          AND record.mortality = revision.reported_mortality
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'current mortality pointer must start at a reported root revision'
        );
    END
    """,
    """
    CREATE TRIGGER trg_daily_record_mortality_current_update_guard
    BEFORE UPDATE ON daily_record_mortality_current
    WHEN NEW.daily_record_id <> OLD.daily_record_id
      OR NOT EXISTS (
          SELECT 1
          FROM daily_mortality_aggregate_revisions AS successor
          JOIN daily_records AS record
            ON record.id = successor.daily_record_id
          WHERE successor.daily_record_id = OLD.daily_record_id
            AND successor.revision_id = NEW.revision_id
            AND successor.previous_revision_id = OLD.revision_id
            AND successor.status = 'reported'
            AND record.mortality = successor.reported_mortality
            AND (
                EXISTS (
                    SELECT 1
                    FROM population_correction_decisions AS decision
                    WHERE decision.old_mortality_revision_id = OLD.revision_id
                      AND decision.new_mortality_revision_id = successor.revision_id
                      AND decision.outcome = 'approved'
                )
                OR EXISTS (
                    SELECT 1
                    FROM population_projection_write_intents AS intent
                    WHERE intent.daily_record_id = successor.daily_record_id
                      AND intent.aggregate_revision_id = successor.revision_id
                      AND intent.expected_mortality = successor.reported_mortality
                      AND intent.status = 'consumed'
                )
            )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'current mortality pointer must advance to an approved successor'
        );
    END
    """,
    """
    CREATE TRIGGER trg_daily_record_mortality_revision_status_gate
    BEFORE INSERT ON daily_mortality_aggregate_revisions
    WHEN NEW.status IN ('missing', 'unavailable')
    BEGIN
        SELECT RAISE(
            ABORT,
            'missing mortality is disabled until the nullable migration'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_events_integrity_guard
    BEFORE INSERT ON population_events
    WHEN NOT EXISTS (
        SELECT 1 FROM population_opening_bases AS opening
        WHERE opening.flock_id = NEW.flock_id
    )
      OR (
          NEW.reporting_precision = 'exact_instant'
          AND NOT EXISTS (
              SELECT 1 FROM population_opening_bases AS opening
              WHERE opening.flock_id = NEW.flock_id
                AND NEW.effective_at >= opening.effective_at
          )
      )
      OR (
          NEW.reporting_precision = 'reporting_period'
          AND NOT EXISTS (
              SELECT 1 FROM population_opening_bases AS opening
              WHERE opening.flock_id = NEW.flock_id
                AND NEW.effective_period_start >= opening.effective_at
          )
      )
      OR (
          NEW.event_kind IN ('transfer_in', 'transfer_out')
          AND (
              EXISTS (
                  SELECT 1 FROM population_transfer_postings AS posting
                  WHERE posting.transfer_id = NEW.transfer_id
              )
              OR NOT EXISTS (
                  SELECT 1 FROM population_transfers AS transfer
                  WHERE transfer.transfer_id = NEW.transfer_id
                    AND transfer.quantity = NEW.quantity
                    AND transfer.effective_at = NEW.effective_at
                    AND transfer.correction_decision_id
                        IS NEW.correction_decision_id
                    AND (
                        (
                            NEW.event_kind = 'transfer_out'
                            AND transfer.source_flock_id = NEW.flock_id
                            AND transfer.destination_flock_id =
                                NEW.counterparty_flock_id
                        )
                        OR (
                            NEW.event_kind = 'transfer_in'
                            AND transfer.destination_flock_id = NEW.flock_id
                            AND transfer.source_flock_id =
                                NEW.counterparty_flock_id
                        )
                    )
              )
          )
      )
      OR (
          NEW.reporting_precision = 'reporting_period'
          AND (
              NOT EXISTS (
                  SELECT 1
                  FROM flocks AS flock
                  JOIN farm_reporting_timezone_history AS setting
                    ON setting.farm_id = flock.farm_id
                   AND setting.timezone_name = NEW.reporting_timezone
                  WHERE flock.id = NEW.flock_id
                    AND setting.effective_from_utc <=
                        NEW.effective_period_start
                    AND setting.effective_from_utc = (
                        SELECT MAX(latest.effective_from_utc)
                        FROM farm_reporting_timezone_history AS latest
                        WHERE latest.farm_id = flock.farm_id
                          AND latest.effective_from_utc <=
                              NEW.effective_period_start
                    )
              )
              OR (
                  NEW.daily_record_id IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM daily_mortality_aggregate_revisions AS revision
                      WHERE revision.daily_record_id = NEW.daily_record_id
                        AND revision.revision_id =
                            NEW.mortality_revision_id
                        AND revision.status = 'reported'
                        AND revision.reported_mortality = NEW.quantity
                        AND revision.record_date = NEW.reporting_date
                        AND revision.reporting_timezone =
                            NEW.reporting_timezone
                        AND revision.reporting_period_start =
                            NEW.effective_period_start
                        AND revision.reporting_period_end =
                            NEW.effective_period_end
                        AND EXISTS (
                            SELECT 1
                            FROM daily_record_mortality_current AS current
                            WHERE current.daily_record_id =
                                revision.daily_record_id
                              AND current.revision_id = revision.revision_id
                        )
                        AND EXISTS (
                            SELECT 1
                            FROM daily_records AS record
                            WHERE record.id = revision.daily_record_id
                              AND record.mortality =
                                  revision.reported_mortality
                        )
                  )
              )
          )
      )
      OR (
          NEW.event_kind = 'reversal'
          AND NOT EXISTS (
              SELECT 1
              FROM population_events AS target
              JOIN population_correction_decisions AS decision
                ON decision.decision_id = NEW.correction_decision_id
               AND decision.outcome = 'approved'
              JOIN population_correction_requests AS request
                ON request.request_id = decision.request_id
              WHERE target.event_id = NEW.reversal_of_event_id
                AND target.event_kind <> 'reversal'
                AND target.flock_id = NEW.flock_id
                AND target.quantity = NEW.quantity
                AND target.reporting_precision = NEW.reporting_precision
                AND (
                    (
                        NEW.reporting_precision = 'exact_instant'
                        AND target.effective_at IS NEW.effective_at
                    )
                    OR (
                        NEW.reporting_precision = 'reporting_period'
                        AND target.effective_period_start
                            IS NEW.effective_period_start
                        AND target.effective_period_end
                            IS NEW.effective_period_end
                        AND target.reporting_date IS NEW.reporting_date
                        AND target.reporting_timezone IS NEW.reporting_timezone
                    )
                )
                AND (
                    (
                        request.target_population_event_id = target.event_id
                        AND target.transfer_id IS NULL
                    )
                    OR (
                        target.transfer_id IS NOT NULL
                        AND request.target_transfer_id = target.transfer_id
                    )
                    OR (
                        target.mortality_revision_id IS NOT NULL
                        AND request.target_mortality_revision_id =
                            target.mortality_revision_id
                    )
                )
          )
      )
      OR (
          NEW.correction_decision_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1
              FROM population_correction_decisions AS decision
              JOIN population_correction_requests AS request
                ON request.request_id = decision.request_id
              WHERE decision.decision_id = NEW.correction_decision_id
                AND decision.outcome = 'approved'
                AND (
                    (
                        NEW.event_kind = 'reversal'
                        AND (
                            request.target_population_event_id =
                                NEW.reversal_of_event_id
                            OR (
                                request.target_transfer_id = (
                                    SELECT target.transfer_id
                                    FROM population_events AS target
                                    WHERE target.event_id =
                                        NEW.reversal_of_event_id
                                )
                            )
                            OR (
                                request.target_mortality_revision_id = (
                                    SELECT target.mortality_revision_id
                                    FROM population_events AS target
                                    WHERE target.event_id =
                                        NEW.reversal_of_event_id
                                )
                            )
                        )
                    )
                    OR (
                        NEW.event_kind NOT IN (
                            'reversal', 'transfer_in', 'transfer_out'
                        )
                        AND (
                            (
                                request.target_population_event_id IS NOT NULL
                                AND decision.new_mortality_revision_id IS NULL
                                AND EXISTS (
                                    SELECT 1
                                    FROM population_events AS target
                                    WHERE target.event_id =
                                        request.target_population_event_id
                                      AND target.transfer_id IS NULL
                                )
                            )
                            OR (
                                request.target_mortality_revision_id IS NOT NULL
                                AND decision.new_mortality_revision_id =
                                    NEW.mortality_revision_id
                            )
                        )
                    )
                    OR (
                        NEW.event_kind IN ('transfer_in', 'transfer_out')
                        AND request.target_transfer_id IS NOT NULL
                        AND request.target_transfer_id <> NEW.transfer_id
                    )
                )
          )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'population event violates integrity'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_transfers_correction_guard
    BEFORE INSERT ON population_transfers
    WHEN NEW.correction_decision_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1
          FROM population_correction_decisions AS decision
          JOIN population_correction_requests AS request
            ON request.request_id = decision.request_id
          WHERE decision.decision_id = NEW.correction_decision_id
            AND decision.outcome = 'approved'
            AND request.target_transfer_id IS NOT NULL
            AND request.target_transfer_id <> NEW.transfer_id
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'replacement transfer requires an approved transfer correction'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_transfer_postings_integrity_guard
    BEFORE INSERT ON population_transfer_postings
    WHEN (
        SELECT count(*) FROM population_events
        WHERE transfer_id = NEW.transfer_id
    ) <> 2
      OR NOT EXISTS (
          SELECT 1
          FROM population_transfers AS transfer
          JOIN population_events AS outgoing
            ON outgoing.transfer_id = transfer.transfer_id
           AND outgoing.event_kind = 'transfer_out'
          JOIN population_events AS incoming
            ON incoming.transfer_id = transfer.transfer_id
           AND incoming.event_kind = 'transfer_in'
          JOIN flocks AS source_flock ON source_flock.id = transfer.source_flock_id
          JOIN flocks AS destination_flock
            ON destination_flock.id = transfer.destination_flock_id
          WHERE transfer.transfer_id = NEW.transfer_id
            AND source_flock.farm_id = destination_flock.farm_id
            AND outgoing.flock_id = transfer.source_flock_id
            AND outgoing.counterparty_flock_id = transfer.destination_flock_id
            AND incoming.flock_id = transfer.destination_flock_id
            AND incoming.counterparty_flock_id = transfer.source_flock_id
            AND outgoing.quantity = transfer.quantity
            AND incoming.quantity = transfer.quantity
            AND outgoing.reporting_precision = 'exact_instant'
            AND incoming.reporting_precision = 'exact_instant'
            AND outgoing.effective_at = transfer.effective_at
            AND incoming.effective_at = transfer.effective_at
            AND outgoing.correction_decision_id
                IS transfer.correction_decision_id
            AND incoming.correction_decision_id
                IS transfer.correction_decision_id
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'transfer posting requires two matching same-farm movement legs'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_correction_requests_transfer_leg_guard
    BEFORE INSERT ON population_correction_requests
    WHEN NEW.target_population_event_id IS NOT NULL
      AND EXISTS (
          SELECT 1 FROM population_events AS target
          WHERE target.event_id = NEW.target_population_event_id
            AND target.transfer_id IS NOT NULL
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'transfer legs require a paired transfer correction request'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_correction_decisions_integrity_guard
    BEFORE INSERT ON population_correction_decisions
    WHEN NOT EXISTS (
        SELECT 1
        FROM population_correction_requests AS request
        WHERE request.request_id = NEW.request_id
          AND (
              (
                  request.target_mortality_revision_id IS NOT NULL
                  AND NEW.old_mortality_revision_id =
                      request.target_mortality_revision_id
                  AND (
                      (
                          NEW.outcome = 'approved'
                          AND NEW.new_mortality_revision_id IS NOT NULL
                          AND EXISTS (
                              SELECT 1
                              FROM daily_mortality_aggregate_revisions AS old_revision
                              JOIN daily_mortality_aggregate_revisions AS new_revision
                                ON new_revision.daily_record_id =
                                    old_revision.daily_record_id
                               AND new_revision.previous_revision_id =
                                    old_revision.revision_id
                               AND new_revision.revision_number =
                                    old_revision.revision_number + 1
                              WHERE old_revision.revision_id =
                                    NEW.old_mortality_revision_id
                                AND new_revision.revision_id =
                                    NEW.new_mortality_revision_id
                          )
                      )
                      OR (
                          NEW.outcome <> 'approved'
                          AND NEW.new_mortality_revision_id IS NULL
                      )
                  )
              )
              OR (
                  request.target_mortality_revision_id IS NULL
                  AND NEW.old_mortality_revision_id IS NULL
                  AND NEW.new_mortality_revision_id IS NULL
              )
          )
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'correction decision does not match its exact request target'
        );
    END
    """,
    """
    CREATE TRIGGER trg_daily_records_managed_mortality_update_guard
    BEFORE UPDATE OF mortality ON daily_records
    WHEN EXISTS (
        SELECT 1
        FROM ledger_daily_record_keys AS key
        WHERE key.daily_record_id = OLD.id
    )
      AND NOT EXISTS (
        SELECT 1
        FROM population_projection_write_intents AS intent
        JOIN population_projection_write_intent_current AS active
          ON active.intent_id = intent.intent_id
         AND active.daily_record_id = intent.daily_record_id
        JOIN daily_mortality_aggregate_revisions AS aggregate
          ON aggregate.daily_record_id = intent.daily_record_id
         AND aggregate.revision_id = intent.aggregate_revision_id
        WHERE intent.daily_record_id = OLD.id
          AND intent.status = 'pending'
          AND intent.expected_old_mortality = OLD.mortality
          AND intent.expected_mortality = NEW.mortality
          AND (
              SELECT count(*) FROM population_projection_write_intents AS pending
              WHERE pending.daily_record_id = OLD.id
                AND pending.status = 'pending'
          ) = 1
          AND aggregate.status = 'reported'
          AND aggregate.reported_mortality = NEW.mortality
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'managed mortality projection requires a controlled write intent'
        );
    END
    """,
    """
    CREATE TRIGGER trg_daily_records_managed_mortality_write_consumed
    AFTER UPDATE OF mortality ON daily_records
    WHEN EXISTS (
        SELECT 1
        FROM ledger_daily_record_keys AS key
        WHERE key.daily_record_id = OLD.id
    )
    BEGIN
        UPDATE population_projection_write_intents
        SET status = 'consumed'
        WHERE intent_id = (
            SELECT active.intent_id
            FROM population_projection_write_intent_current AS active
            WHERE active.daily_record_id = OLD.id
        )
          AND daily_record_id = OLD.id
          AND status = 'pending'
          AND expected_old_mortality = OLD.mortality
          AND expected_mortality = NEW.mortality;
        DELETE FROM population_projection_write_intent_current
        WHERE daily_record_id = OLD.id;
    END
    """,
    """
    CREATE TRIGGER trg_population_projection_write_intent_insert_guard
    BEFORE INSERT ON population_projection_write_intents
    WHEN NEW.status <> 'pending'
      OR NOT EXISTS (
          SELECT 1
          FROM daily_record_mortality_current AS current
          JOIN daily_mortality_aggregate_revisions AS previous
            ON previous.daily_record_id = current.daily_record_id
           AND previous.revision_id = current.revision_id
          JOIN daily_mortality_aggregate_revisions AS aggregate
            ON aggregate.daily_record_id = previous.daily_record_id
           AND aggregate.revision_id = NEW.aggregate_revision_id
           AND aggregate.previous_revision_id = previous.revision_id
           AND aggregate.revision_number = previous.revision_number + 1
           AND aggregate.status = 'reported'
          WHERE current.daily_record_id = NEW.daily_record_id
            AND aggregate.reported_mortality = NEW.expected_mortality
            AND (
                SELECT mortality FROM daily_records
                WHERE id = NEW.daily_record_id
            ) = NEW.expected_old_mortality
      )
      OR EXISTS (
          SELECT 1 FROM population_projection_write_intents AS pending
          WHERE pending.daily_record_id = NEW.daily_record_id
            AND pending.status = 'pending'
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'projection write intent must target a reported aggregate successor'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_projection_write_intent_update_guard
    BEFORE UPDATE ON population_projection_write_intents
    WHEN OLD.status <> 'pending'
      OR NEW.status NOT IN ('consumed', 'invalidated')
      OR NEW.intent_id <> OLD.intent_id
      OR NEW.daily_record_id <> OLD.daily_record_id
      OR NEW.aggregate_revision_id <> OLD.aggregate_revision_id
      OR NEW.expected_old_mortality <> OLD.expected_old_mortality
      OR NEW.expected_mortality <> OLD.expected_mortality
      OR NEW.created_at <> OLD.created_at
      OR (NEW.status = 'consumed' AND (
          NEW.invalidated_at IS NOT NULL OR NEW.invalidation_reason IS NOT NULL
      ))
      OR (NEW.status = 'invalidated' AND (
          NEW.invalidated_at IS NULL OR NEW.invalidation_reason IS NULL
      ))
      OR (NEW.status = 'consumed' AND NOT EXISTS (
          SELECT 1 FROM daily_records AS record
          WHERE record.id = OLD.daily_record_id
            AND record.mortality = OLD.expected_mortality
      ))
    BEGIN
        SELECT RAISE(
            ABORT,
            'projection intent only supports its exact consumed transition'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_projection_intent_current_insert_guard
    BEFORE INSERT ON population_projection_write_intent_current
    WHEN NOT EXISTS (
        SELECT 1 FROM population_projection_write_intents AS intent
        JOIN daily_records AS record ON record.id = intent.daily_record_id
        WHERE intent.intent_id = NEW.intent_id
          AND intent.daily_record_id = NEW.daily_record_id
          AND intent.status = 'pending'
          AND intent.expected_old_mortality = record.mortality
    )
      OR EXISTS (
          SELECT 1 FROM population_projection_write_intent_current
          WHERE daily_record_id = NEW.daily_record_id
      )
    BEGIN
        SELECT RAISE(ABORT, 'active projection intent must be exact and unique');
    END
    """,
    """
    CREATE TRIGGER trg_population_projection_intent_current_delete_guard
    BEFORE DELETE ON population_projection_write_intent_current
    WHEN NOT EXISTS (
        SELECT 1 FROM population_projection_write_intents AS intent
        WHERE intent.intent_id = OLD.intent_id
          AND intent.daily_record_id = OLD.daily_record_id
          AND intent.status IN ('consumed', 'invalidated')
    )
    BEGIN
        SELECT RAISE(ABORT, 'active intent can be cleared only after resolution');
    END
    """,
    """
    CREATE TRIGGER trg_population_projection_intent_current_update_guard
    BEFORE UPDATE ON population_projection_write_intent_current
    BEGIN
        SELECT RAISE(ABORT, 'active projection intent pointer is immutable');
    END
    """,
    """
    CREATE TRIGGER trg_population_projection_intent_invalidated_cleanup
    AFTER UPDATE OF status ON population_projection_write_intents
    WHEN NEW.status = 'invalidated'
    BEGIN
        DELETE FROM population_projection_write_intent_current
        WHERE intent_id = NEW.intent_id;
    END
    """,
    """
    CREATE TRIGGER trg_population_correction_completion_exact_guard
    BEFORE INSERT ON population_correction_completion_markers
    WHEN NOT EXISTS (
        SELECT 1
        FROM population_correction_decisions AS decision
        JOIN population_correction_requests AS request
          ON request.request_id = decision.request_id
        WHERE decision.decision_id = NEW.decision_id
          AND decision.outcome = 'approved'
          AND NEW.effect_count =
              (
                  SELECT count(*)
                  FROM population_correction_effects AS effect
                  WHERE effect.decision_id = NEW.decision_id
                    AND effect.request_id = request.request_id
              )
          AND NOT EXISTS (
              SELECT 1
              FROM population_correction_effects AS effect
              WHERE effect.decision_id = NEW.decision_id
                AND (
                    effect.request_id <> request.request_id
                    OR (
                        request.target_population_event_id IS NOT NULL
                        AND (
                            effect.target_event_id IS NOT
                                request.target_population_event_id
                            OR effect.effect_kind NOT IN (
                                'event_reversal', 'event_replacement'
                            )
                        )
                    )
                    OR (
                        request.target_transfer_id IS NOT NULL
                        AND (
                            effect.target_transfer_id IS NOT
                                request.target_transfer_id
                            OR effect.target_event_id IS NULL
                            OR effect.effect_kind NOT IN (
                                'transfer_reversal', 'transfer_replacement'
                            )
                            OR NOT EXISTS (
                                SELECT 1 FROM population_events AS original_leg
                                WHERE original_leg.event_id = effect.target_event_id
                                  AND original_leg.transfer_id =
                                      request.target_transfer_id
                                  AND original_leg.event_kind IN (
                                      'transfer_in', 'transfer_out'
                                  )
                            )
                        )
                    )
                    OR (
                        request.target_mortality_revision_id IS NOT NULL
                        AND (
                            effect.effect_kind NOT IN (
                                'contribution_revision', 'event_reversal',
                                'event_replacement'
                            )
                            OR (
                                effect.effect_kind = 'contribution_revision'
                                AND NOT EXISTS (
                                    SELECT 1
                                    FROM daily_mortality_aggregate_memberships
                                        AS old_membership
                                    JOIN daily_mortality_aggregate_memberships
                                        AS new_membership
                                      ON new_membership.aggregate_revision_id =
                                         decision.new_mortality_revision_id
                                    WHERE old_membership.aggregate_revision_id =
                                          request.target_mortality_revision_id
                                      AND old_membership.contribution_revision_id =
                                          effect.target_revision_id
                                      AND new_membership.contribution_revision_id =
                                          effect.result_revision_id
                                )
                            )
                            OR (
                                effect.effect_kind IN (
                                    'event_reversal', 'event_replacement'
                                )
                                AND NOT EXISTS (
                                    SELECT 1
                                    FROM population_events AS linked_event
                                    JOIN daily_mortality_aggregate_memberships
                                        AS old_membership
                                      ON old_membership.aggregate_revision_id =
                                         request.target_mortality_revision_id
                                     AND old_membership.contribution_revision_id =
                                         linked_event.canonical_contribution_revision_id
                                    JOIN population_correction_effects
                                        AS revision_effect
                                      ON revision_effect.decision_id =
                                         NEW.decision_id
                                     AND revision_effect.effect_kind =
                                         'contribution_revision'
                                     AND revision_effect.target_revision_id =
                                         linked_event.canonical_contribution_revision_id
                                    WHERE linked_event.event_id = effect.target_event_id
                                      AND linked_event.canonical_aggregate_revision_id =
                                          request.target_mortality_revision_id
                                      AND linked_event.event_kind = 'mortality'
                                )
                            )
                        )
                    )
                )
          )
          AND (
              (
                  NEW.completion_kind = 'transfer_cancellation'
                  AND request.target_transfer_id IS NOT NULL
                  AND (
                      SELECT count(*)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_reversal'
                  ) = 2
                  AND (
                      SELECT count(DISTINCT effect.target_event_id)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_reversal'
                        AND effect.target_transfer_id = request.target_transfer_id
                  ) = 2
                  AND NOT EXISTS (
                      SELECT 1
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_reversal'
                        AND effect.target_transfer_id = request.target_transfer_id
                        AND NOT EXISTS (
                            SELECT 1
                            FROM population_events AS original_leg
                            JOIN population_events AS reversal
                              ON reversal.event_id = effect.result_event_id
                             AND reversal.event_kind = 'reversal'
                             AND reversal.correction_decision_id = NEW.decision_id
                             AND reversal.reversal_of_event_id = original_leg.event_id
                            WHERE original_leg.event_id = effect.target_event_id
                              AND original_leg.transfer_id = request.target_transfer_id
                        )
                  )
                  AND (
                      SELECT count(*)
                      FROM population_events AS original_leg
                      WHERE original_leg.transfer_id = request.target_transfer_id
                        AND original_leg.event_kind IN ('transfer_out', 'transfer_in')
                  ) = 2
                  AND NOT EXISTS (
                      SELECT 1
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind IN (
                            'transfer_replacement',
                            'event_replacement'
                        )
                  )
                  AND json_extract(request.proposed_payload, '$.version') = 1
                  AND json_extract(request.proposed_payload, '$.operation') =
                      'transfer_cancellation'
                  AND json_extract(request.proposed_payload, '$.target_transfer_id') =
                      request.target_transfer_id
                  AND json_extract(
                      request.proposed_payload, '$.target_out_event_id'
                  ) = (
                      SELECT event_id FROM population_events
                      WHERE transfer_id = request.target_transfer_id
                        AND event_kind = 'transfer_out'
                  )
                  AND json_extract(request.proposed_payload, '$.target_in_event_id') = (
                      SELECT event_id FROM population_events
                      WHERE transfer_id = request.target_transfer_id
                        AND event_kind = 'transfer_in'
                  )
                  AND json_extract(
                      request.proposed_payload, '$.reversal_out_event_id'
                  ) = (
                      SELECT result_event_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_reversal'
                        AND target_event_id = json_extract(
                            request.proposed_payload, '$.target_out_event_id'
                        )
                  )
                  AND json_extract(
                      request.proposed_payload, '$.reversal_in_event_id'
                  ) = (
                      SELECT result_event_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_reversal'
                        AND target_event_id = json_extract(
                            request.proposed_payload, '$.target_in_event_id'
                        )
                  )
                  AND (SELECT count(*) FROM json_each(request.proposed_payload)) = 7
                  AND NOT EXISTS (
                      SELECT 1 FROM json_each(request.proposed_payload)
                      WHERE key NOT IN (
                          'version', 'operation', 'target_transfer_id',
                          'target_out_event_id', 'target_in_event_id',
                          'reversal_out_event_id', 'reversal_in_event_id'
                      )
                  )
              )
              OR (
                  NEW.completion_kind = 'transfer_replacement'
                  AND request.target_transfer_id IS NOT NULL
                  AND (
                      SELECT count(*)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_reversal'
                  ) = 2
                  AND (
                      SELECT count(*)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_replacement'
                  ) = 2
                  AND (
                      SELECT count(DISTINCT effect.target_event_id)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_reversal'
                        AND effect.target_transfer_id = request.target_transfer_id
                  ) = 2
                  AND (
                      SELECT count(DISTINCT effect.target_event_id)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_replacement'
                        AND effect.target_transfer_id = request.target_transfer_id
                  ) = 2
                  AND (
                      SELECT count(DISTINCT effect.result_transfer_id)
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_replacement'
                  ) = 1
                  AND NOT EXISTS (
                      SELECT 1
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_reversal'
                        AND effect.target_transfer_id = request.target_transfer_id
                        AND NOT EXISTS (
                            SELECT 1
                            FROM population_events AS original_leg
                            JOIN population_events AS reversal
                              ON reversal.event_id = effect.result_event_id
                             AND reversal.event_kind = 'reversal'
                             AND reversal.correction_decision_id = NEW.decision_id
                             AND reversal.reversal_of_event_id = original_leg.event_id
                            WHERE original_leg.event_id = effect.target_event_id
                              AND original_leg.transfer_id = request.target_transfer_id
                        )
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'transfer_replacement'
                        AND effect.target_transfer_id = request.target_transfer_id
                        AND NOT EXISTS (
                            SELECT 1
                            FROM population_events AS original_leg
                            JOIN population_events AS replacement_leg
                              ON replacement_leg.event_id = effect.result_event_id
                             AND replacement_leg.transfer_id = effect.result_transfer_id
                             AND replacement_leg.event_kind = original_leg.event_kind
                             AND replacement_leg.correction_decision_id =
                                 NEW.decision_id
                            JOIN population_transfers AS replacement_header
                              ON replacement_header.transfer_id =
                                 effect.result_transfer_id
                             AND replacement_header.correction_decision_id =
                                 NEW.decision_id
                            JOIN population_transfer_postings AS replacement_posting
                              ON replacement_posting.transfer_id =
                                 effect.result_transfer_id
                            WHERE original_leg.event_id = effect.target_event_id
                              AND original_leg.transfer_id = request.target_transfer_id
                        )
                  )
                  AND json_extract(request.proposed_payload, '$.version') = 1
                  AND json_extract(request.proposed_payload, '$.operation') =
                      'transfer_replacement'
                  AND json_extract(request.proposed_payload, '$.target_transfer_id') =
                      request.target_transfer_id
                  AND json_extract(
                      request.proposed_payload, '$.target_out_event_id'
                  ) = (
                      SELECT event_id FROM population_events
                      WHERE transfer_id = request.target_transfer_id
                        AND event_kind = 'transfer_out'
                  )
                  AND json_extract(request.proposed_payload, '$.target_in_event_id') = (
                      SELECT event_id FROM population_events
                      WHERE transfer_id = request.target_transfer_id
                        AND event_kind = 'transfer_in'
                  )
                  AND json_extract(
                      request.proposed_payload, '$.reversal_out_event_id'
                  ) = (
                      SELECT result_event_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_reversal'
                        AND target_event_id = json_extract(
                            request.proposed_payload, '$.target_out_event_id'
                        )
                  )
                  AND json_extract(
                      request.proposed_payload, '$.reversal_in_event_id'
                  ) = (
                      SELECT result_event_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_reversal'
                        AND target_event_id = json_extract(
                            request.proposed_payload, '$.target_in_event_id'
                        )
                  )
                  AND json_extract(
                      request.proposed_payload, '$.replacement_transfer_id'
                  ) = (
                      SELECT result_transfer_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_replacement'
                  )
                  AND json_extract(
                      request.proposed_payload, '$.replacement_out_event_id'
                  ) = (
                      SELECT result_event_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_replacement'
                        AND target_event_id = json_extract(
                            request.proposed_payload, '$.target_out_event_id'
                        )
                  )
                  AND json_extract(
                      request.proposed_payload, '$.replacement_in_event_id'
                  ) = (
                      SELECT result_event_id FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'transfer_replacement'
                        AND target_event_id = json_extract(
                            request.proposed_payload, '$.target_in_event_id'
                        )
                  )
                  AND json_type(request.proposed_payload, '$.replacement') = 'object'
                  AND (SELECT count(*) FROM json_each(request.proposed_payload)) = 11
                  AND NOT EXISTS (
                      SELECT 1 FROM json_each(request.proposed_payload)
                      WHERE key NOT IN (
                          'version', 'operation', 'target_transfer_id',
                          'target_out_event_id', 'target_in_event_id',
                          'reversal_out_event_id', 'reversal_in_event_id',
                          'replacement_transfer_id', 'replacement_out_event_id',
                          'replacement_in_event_id', 'replacement'
                      )
                  )
                  AND (SELECT count(*) FROM json_each(
                      request.proposed_payload, '$.replacement'
                  )) = 4
                  AND NOT EXISTS (
                      SELECT 1
                      FROM json_each(request.proposed_payload, '$.replacement')
                      WHERE key NOT IN (
                          'source_flock_id', 'destination_flock_id',
                          'quantity', 'effective_at'
                      )
                  )
                  AND EXISTS (
                      SELECT 1
                      FROM population_transfers AS replacement
                      WHERE replacement.transfer_id = json_extract(
                          request.proposed_payload, '$.replacement_transfer_id'
                      )
                        AND replacement.source_flock_id = json_extract(
                            request.proposed_payload,
                            '$.replacement.source_flock_id'
                        )
                        AND replacement.destination_flock_id = json_extract(
                            request.proposed_payload,
                            '$.replacement.destination_flock_id'
                        )
                        AND replacement.quantity = json_extract(
                            request.proposed_payload, '$.replacement.quantity'
                        )
                        AND replacement.effective_at = json_extract(
                            request.proposed_payload, '$.replacement.effective_at'
                        )
                        AND replacement.correction_decision_id = NEW.decision_id
                  )
              )
              OR (
                  NEW.completion_kind = 'event_correction'
                  AND request.target_population_event_id IS NOT NULL
                  AND EXISTS (
                      SELECT 1 FROM population_events AS target
                      WHERE target.event_id = request.target_population_event_id
                        AND target.transfer_id IS NULL
                  )
                  AND (
                      SELECT count(*) FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'event_reversal'
                        AND effect.target_event_id = request.target_population_event_id
                  ) = 1
                  AND (
                      SELECT count(*) FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'event_replacement'
                        AND effect.target_event_id = request.target_population_event_id
                  ) = 1
                  AND (
                      SELECT count(*)
                      FROM population_correction_effects AS effect
                      JOIN population_events AS reversal
                        ON reversal.event_id = effect.result_event_id
                       AND reversal.event_kind = 'reversal'
                       AND reversal.reversal_of_event_id =
                           request.target_population_event_id
                       AND reversal.correction_decision_id = NEW.decision_id
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'event_reversal'
                        AND effect.target_event_id =
                            request.target_population_event_id
                  ) = 1
                  AND (
                      SELECT count(*)
                      FROM population_correction_effects AS effect
                      JOIN population_events AS replacement
                        ON replacement.event_id = effect.result_event_id
                       AND replacement.correction_decision_id = NEW.decision_id
                       AND replacement.event_kind <> 'reversal'
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'event_replacement'
                        AND effect.target_event_id =
                            request.target_population_event_id
                  ) = 1
                  AND NEW.effect_count = 2
                  AND json_extract(request.proposed_payload, '$.version') = 1
                  AND json_extract(request.proposed_payload, '$.operation') =
                      'event_correction'
                  AND json_extract(request.proposed_payload, '$.target_event_id') =
                      request.target_population_event_id
                  AND json_extract(request.proposed_payload, '$.reversal_event_id') = (
                      SELECT effect.result_event_id
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'event_reversal'
                  )
                  AND json_extract(
                      request.proposed_payload, '$.replacement_event_id'
                  ) = (
                      SELECT effect.result_event_id
                      FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'event_replacement'
                  )
                  AND json_type(request.proposed_payload, '$.replacement') = 'object'
                  AND (SELECT count(*) FROM json_each(request.proposed_payload)) = 6
                  AND NOT EXISTS (
                      SELECT 1 FROM json_each(request.proposed_payload)
                      WHERE key NOT IN (
                          'version', 'operation', 'target_event_id',
                          'reversal_event_id', 'replacement_event_id', 'replacement'
                      )
                  )
                  AND (SELECT count(*) FROM json_each(
                      request.proposed_payload, '$.replacement'
                  )) = 11
                  AND NOT EXISTS (
                      SELECT 1
                      FROM json_each(request.proposed_payload, '$.replacement')
                      WHERE key NOT IN (
                          'event_kind', 'flock_id', 'quantity',
                          'reporting_precision', 'effective_at',
                          'effective_period_start', 'effective_period_end',
                          'reporting_date', 'reporting_timezone',
                          'adjustment_direction', 'reason'
                      )
                  )
                  AND EXISTS (
                      SELECT 1
                      FROM population_events AS replacement
                      WHERE replacement.event_id = json_extract(
                          request.proposed_payload, '$.replacement_event_id'
                      )
                        AND replacement.event_id = (
                            SELECT effect.result_event_id
                            FROM population_correction_effects AS effect
                            WHERE effect.decision_id = NEW.decision_id
                              AND effect.effect_kind = 'event_replacement'
                        )
                        AND replacement.event_kind = json_extract(
                            request.proposed_payload, '$.replacement.event_kind'
                        )
                        AND replacement.flock_id = json_extract(
                            request.proposed_payload, '$.replacement.flock_id'
                        )
                        AND replacement.quantity = json_extract(
                            request.proposed_payload, '$.replacement.quantity'
                        )
                        AND replacement.reporting_precision = json_extract(
                            request.proposed_payload,
                            '$.replacement.reporting_precision'
                        )
                        AND replacement.effective_at IS json_extract(
                            request.proposed_payload, '$.replacement.effective_at'
                        )
                        AND replacement.effective_period_start IS json_extract(
                            request.proposed_payload,
                            '$.replacement.effective_period_start'
                        )
                        AND replacement.effective_period_end IS json_extract(
                            request.proposed_payload,
                            '$.replacement.effective_period_end'
                        )
                        AND replacement.reporting_date IS json_extract(
                            request.proposed_payload, '$.replacement.reporting_date'
                        )
                        AND replacement.reporting_timezone IS json_extract(
                            request.proposed_payload,
                            '$.replacement.reporting_timezone'
                        )
                        AND replacement.adjustment_direction IS json_extract(
                            request.proposed_payload,
                            '$.replacement.adjustment_direction'
                        )
                        AND replacement.reason IS json_extract(
                            request.proposed_payload, '$.replacement.reason'
                        )
                        AND replacement.correction_decision_id = NEW.decision_id
                  )
              )
              OR (
                  NEW.completion_kind = 'mortality_correction'
                  AND request.target_mortality_revision_id IS NOT NULL
                  AND decision.old_mortality_revision_id =
                      request.target_mortality_revision_id
                  AND decision.new_mortality_revision_id IS NOT NULL
                  AND (
                      SELECT count(*) FROM population_correction_effects AS effect
                      WHERE effect.decision_id = NEW.decision_id
                        AND effect.effect_kind = 'contribution_revision'
                  ) = 1
                  AND EXISTS (
                      SELECT 1
                      FROM population_correction_effects AS revision_effect
                      JOIN daily_mortality_aggregate_memberships AS old_membership
                        ON old_membership.aggregate_revision_id =
                           request.target_mortality_revision_id
                       AND old_membership.contribution_revision_id =
                           revision_effect.target_revision_id
                      JOIN daily_mortality_aggregate_memberships AS new_membership
                        ON new_membership.aggregate_revision_id =
                           decision.new_mortality_revision_id
                       AND new_membership.contribution_revision_id =
                           revision_effect.result_revision_id
                      JOIN daily_mortality_contribution_revisions AS successor
                        ON successor.revision_id = revision_effect.result_revision_id
                       AND successor.previous_revision_id =
                           revision_effect.target_revision_id
                       AND successor.correction_decision_id = NEW.decision_id
                      WHERE revision_effect.decision_id = NEW.decision_id
                        AND revision_effect.effect_kind = 'contribution_revision'
                  )
                  AND EXISTS (
                      SELECT 1
                      FROM population_correction_effects AS revision_effect
                      JOIN daily_mortality_contribution_revisions AS successor
                        ON successor.revision_id = revision_effect.result_revision_id
                      JOIN daily_mortality_contribution_current AS contribution_current
                        ON contribution_current.contribution_id =
                           successor.contribution_id
                       AND contribution_current.daily_record_id =
                           successor.daily_record_id
                       AND contribution_current.revision_id = successor.revision_id
                      JOIN daily_mortality_aggregate_revisions AS aggregate
                        ON aggregate.revision_id = decision.new_mortality_revision_id
                       AND aggregate.daily_record_id = successor.daily_record_id
                      JOIN daily_record_mortality_current AS aggregate_current
                        ON aggregate_current.daily_record_id =
                           aggregate.daily_record_id
                       AND aggregate_current.revision_id = aggregate.revision_id
                      JOIN daily_records AS record
                        ON record.id = aggregate.daily_record_id
                       AND record.mortality = aggregate.reported_mortality
                      WHERE revision_effect.decision_id = NEW.decision_id
                        AND revision_effect.effect_kind = 'contribution_revision'
                  )
                  AND json_extract(request.proposed_payload, '$.version') = 1
                  AND json_extract(request.proposed_payload, '$.operation') =
                      'mortality_correction'
                  AND json_extract(
                      request.proposed_payload,
                      '$.target_aggregate_revision_id'
                  ) = request.target_mortality_revision_id
                  AND json_extract(
                      request.proposed_payload,
                      '$.replacement_aggregate_revision_id'
                  ) = decision.new_mortality_revision_id
                  AND json_extract(
                      request.proposed_payload,
                      '$.target_contribution_revision_id'
                  ) = (
                      SELECT target_revision_id
                      FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'contribution_revision'
                  )
                  AND json_extract(
                      request.proposed_payload,
                      '$.replacement_contribution_revision_id'
                  ) = (
                      SELECT result_revision_id
                      FROM population_correction_effects
                      WHERE decision_id = NEW.decision_id
                        AND effect_kind = 'contribution_revision'
                  )
                  AND json_extract(
                      request.proposed_payload, '$.replacement_quantity'
                  ) = (
                      SELECT reported_quantity
                      FROM daily_mortality_contribution_revisions
                      WHERE revision_id = json_extract(
                          request.proposed_payload,
                          '$.replacement_contribution_revision_id'
                      )
                  )
                  AND json_extract(
                      request.proposed_payload,
                      '$.replacement_aggregate_total'
                  ) = (
                      SELECT reported_mortality
                      FROM daily_mortality_aggregate_revisions
                      WHERE revision_id = decision.new_mortality_revision_id
                  )
                  AND json_extract(
                      request.proposed_payload,
                      '$.aggregation_policy_version'
                  ) = (
                      SELECT aggregation_policy_version
                      FROM daily_mortality_aggregate_revisions
                      WHERE revision_id = decision.new_mortality_revision_id
                  )
                  AND json_extract(
                      request.proposed_payload,
                      '$.aggregation_policy_hash'
                  ) = (
                      SELECT aggregation_policy_hash
                      FROM daily_mortality_aggregate_revisions
                      WHERE revision_id = decision.new_mortality_revision_id
                  )
                  AND json_extract(
                      request.proposed_payload,
                      '$.membership_manifest_hash'
                  ) = (
                      SELECT membership_manifest_hash
                      FROM daily_mortality_aggregate_revisions
                      WHERE revision_id = decision.new_mortality_revision_id
                  )
                  AND json_extract(request.proposed_payload, '$.old_event_id') IS (
                      SELECT old_event.event_id
                      FROM population_correction_effects AS revision_effect
                      JOIN population_events AS old_event
                        ON old_event.canonical_contribution_revision_id =
                           revision_effect.target_revision_id
                       AND old_event.canonical_aggregate_revision_id =
                           decision.old_mortality_revision_id
                       AND old_event.event_kind = 'mortality'
                      WHERE revision_effect.decision_id = NEW.decision_id
                        AND revision_effect.effect_kind = 'contribution_revision'
                  )
                  AND json_extract(request.proposed_payload, '$.reversal_event_id') IS (
                      SELECT reversal_effect.result_event_id
                      FROM population_correction_effects AS reversal_effect
                      WHERE reversal_effect.decision_id = NEW.decision_id
                        AND reversal_effect.effect_kind = 'event_reversal'
                  )
                  AND json_extract(
                      request.proposed_payload, '$.replacement_event_id'
                  ) IS (
                      SELECT replacement_effect.result_event_id
                      FROM population_correction_effects AS replacement_effect
                      WHERE replacement_effect.decision_id = NEW.decision_id
                        AND replacement_effect.effect_kind = 'event_replacement'
                  )
                  AND (SELECT count(*) FROM json_each(request.proposed_payload)) = 14
                  AND NOT EXISTS (
                      SELECT 1 FROM json_each(request.proposed_payload)
                      WHERE key NOT IN (
                          'version', 'operation', 'target_aggregate_revision_id',
                          'target_contribution_revision_id',
                          'replacement_contribution_revision_id',
                          'replacement_quantity', 'replacement_aggregate_revision_id',
                          'replacement_aggregate_total', 'old_event_id',
                          'reversal_event_id', 'replacement_event_id',
                          'aggregation_policy_version', 'aggregation_policy_hash',
                          'membership_manifest_hash'
                      )
                  )
                  AND (
                      NOT EXISTS (
                          SELECT 1
                          FROM population_correction_effects AS revision_effect
                          JOIN population_events AS old_event
                            ON old_event.canonical_contribution_revision_id =
                               revision_effect.target_revision_id
                           AND old_event.canonical_aggregate_revision_id =
                               decision.old_mortality_revision_id
                           AND old_event.event_kind = 'mortality'
                          WHERE revision_effect.decision_id = NEW.decision_id
                            AND revision_effect.effect_kind = 'contribution_revision'
                      )
                      OR (
                          SELECT count(*)
                          FROM population_correction_effects AS revision_effect
                          JOIN population_events AS old_event
                            ON old_event.canonical_contribution_revision_id =
                               revision_effect.target_revision_id
                           AND old_event.canonical_aggregate_revision_id =
                               decision.old_mortality_revision_id
                           AND old_event.event_kind = 'mortality'
                          JOIN population_correction_effects AS reversal_effect
                            ON reversal_effect.decision_id = NEW.decision_id
                           AND reversal_effect.effect_kind = 'event_reversal'
                           AND reversal_effect.target_event_id = old_event.event_id
                          JOIN population_events AS reversal_event
                            ON reversal_event.event_id = reversal_effect.result_event_id
                           AND reversal_event.event_kind = 'reversal'
                           AND reversal_event.correction_decision_id =
                               NEW.decision_id
                           AND reversal_event.reversal_of_event_id = old_event.event_id
                          WHERE revision_effect.decision_id = NEW.decision_id
                            AND revision_effect.effect_kind = 'contribution_revision'
                      ) = 1
                  )
                  AND (
                      NOT EXISTS (
                          SELECT 1
                          FROM population_correction_effects AS revision_effect
                          JOIN population_events AS old_event
                            ON old_event.canonical_contribution_revision_id =
                               revision_effect.target_revision_id
                           AND old_event.canonical_aggregate_revision_id =
                               decision.old_mortality_revision_id
                           AND old_event.event_kind = 'mortality'
                          JOIN daily_mortality_contribution_revisions AS successor
                            ON successor.revision_id =
                               revision_effect.result_revision_id
                           AND successor.status = 'reported'
                           AND successor.reported_quantity > 0
                           AND successor.correction_decision_id = NEW.decision_id
                          WHERE revision_effect.decision_id = NEW.decision_id
                            AND revision_effect.effect_kind = 'contribution_revision'
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM population_correction_effects AS effect
                          WHERE effect.decision_id = NEW.decision_id
                            AND effect.effect_kind = 'event_replacement'
                      )
                      OR (
                          SELECT count(*)
                          FROM population_correction_effects AS revision_effect
                          JOIN population_events AS old_event
                            ON old_event.canonical_contribution_revision_id =
                               revision_effect.target_revision_id
                           AND old_event.canonical_aggregate_revision_id =
                               decision.old_mortality_revision_id
                           AND old_event.event_kind = 'mortality'
                          JOIN daily_mortality_contribution_revisions AS successor
                            ON successor.revision_id =
                               revision_effect.result_revision_id
                           AND successor.status = 'reported'
                           AND successor.reported_quantity > 0
                          JOIN population_correction_effects AS replacement_effect
                            ON replacement_effect.decision_id = NEW.decision_id
                           AND replacement_effect.effect_kind = 'event_replacement'
                           AND replacement_effect.target_event_id = old_event.event_id
                          JOIN population_events AS replacement_event
                           ON replacement_event.event_id =
                              replacement_effect.result_event_id
                           AND replacement_event.event_kind = 'mortality'
                           AND replacement_event.correction_decision_id =
                               NEW.decision_id
                           AND replacement_event.canonical_contribution_revision_id =
                               successor.revision_id
                           AND replacement_event.canonical_aggregate_revision_id =
                               decision.new_mortality_revision_id
                          WHERE revision_effect.decision_id = NEW.decision_id
                            AND revision_effect.effect_kind = 'contribution_revision'
                      ) = 1
                  )
              )
          )
    )
    BEGIN
        SELECT RAISE(
            ABORT,
            'correction completion does not match the exact approved effect set'
        );
    END
    """,
    """
    CREATE TRIGGER trg_population_events_canonical_integrity_guard
    BEFORE INSERT ON population_events
    WHEN NEW.ledger_origin = 'canonical'
      AND (
          NEW.event_kind = 'mortality'
          AND (
              NEW.canonical_contribution_revision_id IS NULL
              OR NEW.canonical_aggregate_revision_id IS NULL
              OR NOT EXISTS (
                  SELECT 1
                  FROM daily_mortality_contribution_revisions AS contribution
                  JOIN daily_mortality_aggregate_revisions AS aggregate
                    ON aggregate.daily_record_id = contribution.daily_record_id
                   AND aggregate.revision_id =
                       NEW.canonical_aggregate_revision_id
                  JOIN daily_mortality_aggregate_memberships AS membership
                    ON membership.aggregate_revision_id = aggregate.revision_id
                   AND membership.contribution_revision_id =
                       contribution.revision_id
                   AND membership.disposition = 'additive'
                  JOIN daily_mortality_contribution_current AS current
                    ON current.contribution_id = contribution.contribution_id
                   AND current.revision_id = contribution.revision_id
                  JOIN daily_record_mortality_current AS current_aggregate
                    ON current_aggregate.daily_record_id =
                       aggregate.daily_record_id
                   AND current_aggregate.revision_id = aggregate.revision_id
                  WHERE contribution.revision_id =
                        NEW.canonical_contribution_revision_id
                    AND contribution.daily_record_id = NEW.daily_record_id
                    AND contribution.status = 'reported'
                    AND contribution.reported_quantity = NEW.quantity
                    AND aggregate.status = 'reported'
              )
          )
          OR (
              NEW.event_kind <> 'mortality'
              AND (
                  NEW.canonical_contribution_revision_id IS NOT NULL
                  OR NEW.canonical_aggregate_revision_id IS NOT NULL
              )
          )
      )
    BEGIN
        SELECT RAISE(
            ABORT,
            'canonical population event requires additive contribution evidence'
        );
    END
    """,
)

CREATE_TRIGGER_SQL = (
    *APPEND_ONLY_TRIGGER_SQL,
    *CREATE_INTEGRITY_TRIGGER_SQL,
)

MIGRATION_SQL = "\n".join(
    (*CREATE_TABLE_SQL, SEED_POLICY_SQL, *CREATE_INDEX_SQL, *CREATE_TRIGGER_SQL)
)
CHECKSUM = hashlib.sha256(MIGRATION_SQL.encode("utf-8")).hexdigest()


def upgrade(connection: sqlite3.Connection) -> None:
    """Create the additive persistence structures inside the runner transaction."""
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("Population migration requires foreign keys enabled.")

    for statement in (
        *CREATE_TABLE_SQL,
        SEED_POLICY_SQL,
        *CREATE_INDEX_SQL,
        *CREATE_TRIGGER_SQL,
    ):
        connection.execute(statement)


def _normalise_sql(sql: str | None) -> str:
    return "".join((sql or "").lower().split()).rstrip(";")


def _index_name(statement: str) -> str:
    parts = statement.split()
    return parts[3] if parts[1].upper() == "UNIQUE" else parts[2]


def _columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        row[1]
        for row in connection.execute(f"PRAGMA table_info('{table_name}')").fetchall()
    }


def _foreign_keys(connection: sqlite3.Connection, table_name: str):
    return {
        (row[2], row[3], row[4], row[6].upper())
        for row in connection.execute(
            f"PRAGMA foreign_key_list('{table_name}')"
        ).fetchall()
    }


EXPECTED_COLUMNS = {
    "mortality_aggregation_policy_versions": {
        "policy_version",
        "definition_json",
        "definition_hash",
        "created_at",
    },
    "farm_reporting_timezone_history": {
        "timezone_setting_id",
        "farm_id",
        "timezone_name",
        "effective_from_utc",
        "recorded_at_utc",
        "source_type",
        "source_reference",
        "actor_id",
        "actor_attribution",
    },
    "population_opening_bases": {
        "opening_id",
        "flock_id",
        "timezone_setting_id",
        "opening_population",
        "basis_type",
        "effective_at",
        "recorded_at",
        "source_type",
        "calculation_version",
        "evidence_reference",
        "known_limitations",
        "product_owner_approval_reference",
        "actor_id",
        "actor_attribution",
    },
    "population_opening_basis_sources": {
        "opening_id",
        "source_kind",
        "source_record_id_type",
        "source_record_id",
    },
    "daily_mortality_aggregate_revisions": {
        "revision_id",
        "daily_record_id",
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
    },
    "daily_record_mortality_current": {"daily_record_id", "revision_id"},
    "population_transfers": {
        "transfer_id",
        "source_flock_id",
        "destination_flock_id",
        "quantity",
        "effective_at",
        "recorded_at",
        "source_type",
        "source_reference",
        "counterparty_reference",
        "idempotency_scope",
        "idempotency_key",
        "payload_hash",
        "correction_decision_id",
    },
    "population_events": {
        "event_id",
        "flock_id",
        "event_kind",
        "quantity",
        "reporting_precision",
        "effective_at",
        "effective_period_start",
        "effective_period_end",
        "reporting_date",
        "reporting_timezone",
        "recorded_at",
        "source_type",
        "source_reference",
        "actor_id",
        "actor_attribution",
        "adjustment_direction",
        "reason",
        "daily_record_id",
        "mortality_revision_id",
        "transfer_id",
        "counterparty_flock_id",
        "correction_decision_id",
        "reversal_of_event_id",
        "idempotency_scope",
        "idempotency_key",
        "payload_hash",
        "ledger_origin",
        "canonical_contribution_revision_id",
        "canonical_aggregate_revision_id",
    },
    "population_transfer_postings": {
        "transfer_id",
        "posted_at",
        "posted_by_actor_id",
        "actor_attribution",
    },
    "population_count_observations": {
        "observation_id",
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
        "actor_attribution",
        "coverage_limitations",
        "evidence_reference",
        "notes",
    },
    "population_correction_requests": {
        "request_id",
        "target_population_event_id",
        "target_transfer_id",
        "target_mortality_revision_id",
        "target_snapshot",
        "proposed_payload",
        "payload_format_version",
        "correction_reason",
        "requested_by_actor_id",
        "requester_attribution",
        "requested_at",
        "recorded_at",
        "idempotency_scope",
        "idempotency_key",
        "payload_hash",
    },
    "population_correction_decisions": {
        "decision_id",
        "request_id",
        "outcome",
        "decision_reason",
        "decided_by_actor_id",
        "decider_attribution",
        "decision_at",
        "recorded_at",
        "old_mortality_revision_id",
        "new_mortality_revision_id",
    },
    "daily_mortality_contributions": {
        "contribution_id",
        "daily_record_id",
        "source_namespace",
        "source_reference",
        "recorded_at",
        "actor_id",
        "actor_attribution",
        "idempotency_scope",
        "idempotency_key",
        "payload_hash",
    },
    "daily_mortality_contribution_revisions": {
        "revision_id",
        "contribution_id",
        "daily_record_id",
        "revision_number",
        "status",
        "reported_quantity",
        "recorded_at",
        "source_reference",
        "actor_id",
        "actor_attribution",
        "previous_revision_id",
        "correction_decision_id",
    },
    "daily_mortality_contribution_current": {
        "contribution_id",
        "daily_record_id",
        "revision_id",
    },
    "daily_mortality_aggregate_memberships": {
        "daily_record_id",
        "aggregate_revision_id",
        "contribution_revision_id",
        "disposition",
    },
    "ledger_daily_record_keys": {
        "flock_id",
        "farm_local_reporting_date",
        "daily_record_id",
        "timezone_setting_id",
    },
    "population_correction_effects": {
        "effect_id",
        "decision_id",
        "request_id",
        "effect_kind",
        "target_event_id",
        "target_revision_id",
        "target_transfer_id",
        "result_event_id",
        "result_revision_id",
        "result_transfer_id",
    },
    "population_correction_completion_markers": {
        "decision_id",
        "completed_at",
        "completion_kind",
        "effect_count",
        "completion_payload_hash",
        "actor_id",
        "actor_attribution",
    },
    "population_projection_write_intents": {
        "intent_id",
        "daily_record_id",
        "aggregate_revision_id",
        "expected_old_mortality",
        "expected_mortality",
        "status",
        "invalidated_at",
        "invalidation_reason",
        "created_at",
    },
    "population_projection_write_intent_current": {
        "daily_record_id",
        "intent_id",
    },
}

EXPECTED_FOREIGN_KEYS = {
    "mortality_aggregation_policy_versions": set(),
    "farm_reporting_timezone_history": {
        ("farms", "farm_id", "id", "RESTRICT"),
    },
    "population_opening_bases": {
        ("flocks", "flock_id", "id", "RESTRICT"),
        (
            "farm_reporting_timezone_history",
            "timezone_setting_id",
            "timezone_setting_id",
            "RESTRICT",
        ),
    },
    "population_opening_basis_sources": {
        ("population_opening_bases", "opening_id", "opening_id", "RESTRICT"),
    },
    "daily_mortality_aggregate_revisions": {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        (
            "daily_mortality_aggregate_revisions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "previous_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        (
            "mortality_aggregation_policy_versions",
            "aggregation_policy_version",
            "policy_version",
            "RESTRICT",
        ),
        (
            "mortality_aggregation_policy_versions",
            "aggregation_policy_hash",
            "definition_hash",
            "RESTRICT",
        ),
    },
    "daily_record_mortality_current": {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        (
            "daily_mortality_aggregate_revisions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "population_transfers": {
        ("flocks", "source_flock_id", "id", "RESTRICT"),
        ("flocks", "destination_flock_id", "id", "RESTRICT"),
        (
            "population_correction_decisions",
            "correction_decision_id",
            "decision_id",
            "RESTRICT",
        ),
    },
    "population_events": {
        ("flocks", "flock_id", "id", "RESTRICT"),
        ("flocks", "counterparty_flock_id", "id", "RESTRICT"),
        ("population_transfers", "transfer_id", "transfer_id", "RESTRICT"),
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        ("daily_records", "flock_id", "flock_id", "RESTRICT"),
        (
            "daily_mortality_aggregate_revisions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "mortality_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        (
            "population_correction_decisions",
            "correction_decision_id",
            "decision_id",
            "RESTRICT",
        ),
        (
            "population_events",
            "reversal_of_event_id",
            "event_id",
            "RESTRICT",
        ),
        ("population_events", "flock_id", "flock_id", "RESTRICT"),
        (
            "daily_mortality_contribution_revisions",
            "canonical_contribution_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "canonical_aggregate_revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "population_transfer_postings": {
        ("population_transfers", "transfer_id", "transfer_id", "RESTRICT"),
    },
    "population_count_observations": {
        ("flocks", "flock_id", "id", "RESTRICT"),
    },
    "population_correction_requests": {
        (
            "population_events",
            "target_population_event_id",
            "event_id",
            "RESTRICT",
        ),
        (
            "population_transfers",
            "target_transfer_id",
            "transfer_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "target_mortality_revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "population_correction_decisions": {
        (
            "population_correction_requests",
            "request_id",
            "request_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "old_mortality_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "new_mortality_revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "daily_mortality_contributions": {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
    },
    "daily_mortality_contribution_revisions": {
        (
            "daily_mortality_contributions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_contributions",
            "contribution_id",
            "contribution_id",
            "RESTRICT",
        ),
        (
            "population_correction_decisions",
            "correction_decision_id",
            "decision_id",
            "RESTRICT",
        ),
    },
    "daily_mortality_contribution_current": {
        (
            "daily_mortality_contributions",
            "contribution_id",
            "contribution_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_contribution_revisions",
            "revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "daily_mortality_aggregate_memberships": {
        (
            "daily_mortality_aggregate_revisions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "aggregate_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_contribution_revisions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_contribution_revisions",
            "contribution_revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "ledger_daily_record_keys": {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        ("daily_records", "flock_id", "flock_id", "RESTRICT"),
        (
            "farm_reporting_timezone_history",
            "timezone_setting_id",
            "timezone_setting_id",
            "RESTRICT",
        ),
    },
    "population_correction_effects": {
        (
            "population_correction_decisions",
            "decision_id",
            "decision_id",
            "RESTRICT",
        ),
        (
            "population_correction_requests",
            "request_id",
            "request_id",
            "RESTRICT",
        ),
        ("population_events", "target_event_id", "event_id", "RESTRICT"),
        (
            "daily_mortality_contribution_revisions",
            "target_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        ("population_transfers", "target_transfer_id", "transfer_id", "RESTRICT"),
        ("population_events", "result_event_id", "event_id", "RESTRICT"),
        (
            "daily_mortality_contribution_revisions",
            "result_revision_id",
            "revision_id",
            "RESTRICT",
        ),
        ("population_transfers", "result_transfer_id", "transfer_id", "RESTRICT"),
    },
    "population_correction_completion_markers": {
        (
            "population_correction_decisions",
            "decision_id",
            "decision_id",
            "RESTRICT",
        ),
    },
    "population_projection_write_intents": {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        (
            "daily_mortality_aggregate_revisions",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
        (
            "daily_mortality_aggregate_revisions",
            "aggregate_revision_id",
            "revision_id",
            "RESTRICT",
        ),
    },
    "population_projection_write_intent_current": {
        ("daily_records", "daily_record_id", "id", "RESTRICT"),
        (
            "population_projection_write_intents",
            "intent_id",
            "intent_id",
            "RESTRICT",
        ),
        (
            "population_projection_write_intents",
            "daily_record_id",
            "daily_record_id",
            "RESTRICT",
        ),
    },
}


def validate(connection: sqlite3.Connection) -> None:
    """Validate all additive population tables and their guards."""
    if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("Population schema validation requires foreign keys on.")

    actual_tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    missing_tables = set(EXPECTED_COLUMNS) - actual_tables
    if missing_tables:
        raise RuntimeError(f"Population tables are missing: {sorted(missing_tables)}.")

    policy = connection.execute(
        """SELECT definition_json, definition_hash
           FROM mortality_aggregation_policy_versions
           WHERE policy_version = ?""",
        (POLICY_VERSION,),
    ).fetchone()
    if (
        policy is None
        or policy["definition_json"] != POLICY_DEFINITION_JSON
        or policy["definition_hash"] != POLICY_DEFINITION_HASH
    ):
        raise RuntimeError(
            "The supported mortality aggregation policy is missing or altered."
        )

    expected_table_sql = {
        statement.split("(", 1)[0].split()[-1].strip('"'): _normalise_sql(statement)
        for statement in CREATE_TABLE_SQL
    }
    for table_name, expected_columns in EXPECTED_COLUMNS.items():
        actual_columns = _columns(connection, table_name)
        if actual_columns != expected_columns:
            raise RuntimeError(
                f"{table_name} columns differ: "
                f"missing={sorted(expected_columns - actual_columns)}, "
                f"extra={sorted(actual_columns - expected_columns)}."
            )
        actual_fk = _foreign_keys(connection, table_name)
        if actual_fk != EXPECTED_FOREIGN_KEYS[table_name]:
            raise RuntimeError(
                f"{table_name} foreign keys differ: "
                f"missing={sorted(EXPECTED_FOREIGN_KEYS[table_name] - actual_fk)}, "
                f"extra={sorted(actual_fk - EXPECTED_FOREIGN_KEYS[table_name])}."
            )
        actual_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        if (
            actual_sql is None
            or _normalise_sql(actual_sql[0]) != expected_table_sql[table_name]
        ):
            raise RuntimeError(f"{table_name} DDL differs from the expected schema.")

    expected_indexes = {
        _index_name(statement): _normalise_sql(statement)
        for statement in CREATE_INDEX_SQL
    }
    actual_indexes = {
        row[0]: _normalise_sql(row[1])
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index'"
        ).fetchall()
        if row[0] in expected_indexes
    }
    if actual_indexes != expected_indexes:
        mismatched_indexes = sorted(
            name
            for name in actual_indexes.keys() & expected_indexes.keys()
            if actual_indexes[name] != expected_indexes[name]
        )
        raise RuntimeError(
            "Population indexes differ from expected definitions: "
            f"missing={sorted(expected_indexes.keys() - actual_indexes.keys())}, "
            f"mismatched={mismatched_indexes}."
        )

    expected_triggers = {
        statement.split()[2]: _normalise_sql(statement)
        for statement in CREATE_TRIGGER_SQL
    }
    actual_triggers = {
        row[0]: _normalise_sql(row[1])
        for row in connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger'"
        ).fetchall()
        if row[0] in expected_triggers
    }
    if actual_triggers != expected_triggers:
        mismatched_triggers = sorted(
            name
            for name in actual_triggers.keys() & expected_triggers.keys()
            if actual_triggers[name] != expected_triggers[name]
        )
        raise RuntimeError(
            "Population triggers differ from expected definitions: "
            f"missing={sorted(expected_triggers.keys() - actual_triggers.keys())}, "
            f"mismatched={mismatched_triggers}."
        )

    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RuntimeError(
            f"Population schema has {len(violations)} foreign-key violation(s)."
        )
