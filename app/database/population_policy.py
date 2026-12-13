"""Versioned, deliberately conservative mortality aggregation policy."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

POLICY_VERSION = "explicit-additive-v1"
POLICY_DEFINITION: Mapping[str, Any] = {
    "version": 1,
    "counts": "only explicitly additive reported contribution revisions",
    "non_additive_dispositions": [
        "corroborating",
        "excluded",
        "overlapping",
        "pending",
        "superseded",
    ],
    "unknown_dispositions": "reject",
    "source_admissibility": "unresolved sources must be pending or excluded",
}
POLICY_DEFINITION_JSON = json.dumps(
    POLICY_DEFINITION, ensure_ascii=False, sort_keys=True, separators=(",", ":")
)
POLICY_DEFINITION_HASH = hashlib.sha256(
    POLICY_DEFINITION_JSON.encode("utf-8")
).hexdigest()


def canonical_membership_manifest(
    memberships: Mapping[str, str],
) -> list[dict[str, str]]:
    """Return stable exact revision/disposition pairs for hashing and storage."""
    return [
        {"contribution_revision_id": revision_id, "disposition": disposition}
        for revision_id, disposition in sorted(memberships.items())
    ]


def membership_manifest_hash(
    memberships: Mapping[str, str], policy_version: str = POLICY_VERSION
) -> str:
    payload = {
        "policy_version": policy_version,
        "policy_hash": POLICY_DEFINITION_HASH,
        "memberships": canonical_membership_manifest(memberships),
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
