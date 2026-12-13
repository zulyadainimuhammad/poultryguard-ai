# H1.1.4 — SQLite Technical Feasibility Proof of Concept

**Status:** ISOLATED TECHNICAL PROOF OF CONCEPT — NOT PRODUCTION APPROVAL<br>
**Repository:** `poultryguard-ai-h1-1-worktree`<br>
**Branch:** `feat/h1-1-production-data-foundation`<br>
**Date:** 2026-12-11<br>
**Design references:** [H1_1_POPULATION_DOMAIN_DESIGN.md](H1_1_POPULATION_DOMAIN_DESIGN.md) and [H1_1_PERSISTENCE_MIGRATION_PLAN.md](H1_1_PERSISTENCE_MIGRATION_PLAN.md)

## 1. Purpose and boundaries

This proof of concept (PoC) tested SQLite behaviors relevant to the proposed H1.1 population persistence design. Experiments used Python's standard-library `sqlite3`, pytest, and disposable databases under pytest temporary directories. The existing migration upgrade functions were applied only to these disposable databases where needed to reproduce the current dependent schema.

No application database was opened, migrated, or changed. No production application code, existing migration, schema, or existing test was edited for this PoC. The new isolated test module is [tests/unit/test_sqlite_feasibility_poc.py](tests/unit/test_sqlite_feasibility_poc.py). This report does not approve the domain design, production migration, population calculations, or analytics cutover.

### Environment and commands

- Python: 3.11.9
- SQLite: 3.45.1
- pytest: 9.2.0
- Standard-library IANA `zoneinfo` support: available

Commands and results:

| Command | Result |
|---|---|
| `python -m pytest -q tests/unit/test_sqlite_feasibility_poc.py` | **24 passed in 21.18s** |
| `python -m pytest -q tests/unit/test_sqlite_feasibility_poc.py tests/unit/test_migrations.py tests/unit/test_unit_of_work.py` | **79 passed in 42.93s** |
| `ruff check tests/unit/test_sqlite_feasibility_poc.py` | **All checks passed** |
| `ruff format --check tests/unit/test_sqlite_feasibility_poc.py` | **1 file already formatted** |
| `git diff --check` | **Passed; no whitespace errors** |

## 2. Experiment outcomes

| Area | Status | Summary |
|---|---|---|
| Foreign-key enforcement | **PASS** | Isolated connections with foreign keys enabled reject invalid references; parent/child behavior and rollback preserve consistency. |
| Append-only / `INSERT OR REPLACE` | **PASS with a required pattern** | A delete-only guard is insufficient when recursive triggers are off. A `BEFORE INSERT` identity-collision guard blocked tested replacements with recursive triggers both on and off. |
| Transaction atomicity | **PASS** | Shared-connection writes committed or rolled back together; `BEGIN IMMEDIATE` and the existing UnitOfWork behavior were exercised. |
| Mortality revisions and current projection | **PASS** | Immutable revisions, current pointer, compatibility projection and ledger-event identity remained traceable and transactional in the representative schema. |
| Transfer integrity | **PASS** | Posting required exactly two matching legs; incomplete, duplicate, mismatched and partial correction states were rejected or rolled back atomically. |
| Chronology and population invariants | **PARTIAL — same-time policy BLOCKED** | Distinct effective times yielded deterministic results; negative balances and backdated invalidations were rejected. Equal-time ordering was not selected and remains unresolved. |
| Farm timezone handling | **PASS technically — domain interpretation BLOCKED** | UTC boundaries, effective-dated timezone selection, DST day lengths, and ambiguous/nonexistent local times were exercised. Population-period interpretation still requires qualified review. |
| Nullable mortality table rebuild | **PARTIAL — runner-style approach FAIL; controlled prototype PASS; production acceptance BLOCKED** | Deferred-FK rebuild failed at commit and rolled back. A separate disposable-database protocol with FKs disabled before the transaction preserved tested data and schema objects, but is not compatible with the current runner as-is. |

## 3. Detailed findings

### 3.1 Foreign-key enforcement

**What and why:** Tested connection-level enforcement, invalid references, parent/child deletion behavior, and rollback. These establish whether isolated writes can preserve referential integrity.

**Setup and expected outcome:** Each PoC database used an explicit connection factory. It enabled `PRAGMA foreign_keys=ON`; tests asserted invalid references fail, valid parent/child inserts succeed, restrictive relationships reject disallowed parent deletion, and rollback restores the pre-transaction state.

**Actual outcome — PASS:** All assertions passed. A standalone `sqlite3` connection otherwise defaults foreign-key enforcement off. Inspection of [app/database/connection.py](app/database/connection.py) found the application connection factory enables foreign keys; it does not configure `PRAGMA recursive_triggers`. The current migration runner also requires foreign keys enabled and checks referential integrity.

**Remaining risk:** This PoC proves the tested factory and isolated connections, not every possible future connection path. Each connection-creation path must continue to enable foreign keys before beginning a transaction.

### 3.2 Append-only protection and `INSERT OR REPLACE`

**What and why:** Tested `UPDATE`, `DELETE`, and `INSERT OR REPLACE` against protected history with `recursive_triggers` both `OFF` and `ON`. SQLite replacement may delete a conflicting row, so ordinary append-only update/delete triggers alone may not protect historical identity.

**Setup and expected outcome:** Disposable tables used immutable-record triggers and collision identities. The current measurement-observation migration's insert guard was also applied to a disposable database. Expected: protected records cannot be changed or replaced under either recursive-trigger setting.

**Actual outcome — PASS for the insert-guard pattern; delete-only pattern unsafe when recursive triggers are off:**

- `UPDATE` and direct `DELETE` were rejected by their protection triggers.
- With a delete-only trigger, `INSERT OR REPLACE` replaced the historical row when `recursive_triggers=OFF`; with recursive triggers on, the delete trigger blocked it. The delete-only pattern is therefore not safe across the current connection configurations.
- A `BEFORE INSERT` guard that rejects collisions on immutable primary and unique identities blocked replacements with recursive triggers both `OFF` and `ON`.
- The existing measurement-observation insert guard blocked tested replacement by primary observation identity and by an already-used `supersedes_observation_id`, with either recursive-trigger setting.

**Safest proven pattern:** Keep a `BEFORE INSERT` collision guard for every immutable primary and unique business identity, in addition to update/delete protection. Do not rely on recursive delete triggers as the sole defense against `REPLACE`. Configure and test recursive-trigger behavior explicitly if any other protection relies on recursive trigger execution.

**Remaining risk:** The PoC covers representative identities, not every proposed population table, conflict target, cascade, or SQLite statement form. A complete schema-specific trigger matrix remains an engineering acceptance gate.

### 3.3 Transaction atomicity

**What and why:** Tested multi-write operations, commit, exception rollback, `BEGIN IMMEDIATE`, and absence of partial transfer/revision state. Atomic transactions are required for linked population events and projections.

**Setup and expected outcome:** Disposable databases were used for related writes. A temporary connection was supplied to the existing UnitOfWork implementation; no implementation changes were made. Expected: all writes commit together or roll back together, and `BEGIN IMMEDIATE` obtains the write reservation before application-level validation proceeds.

**Actual outcome — PASS:** Successful operations persisted the complete write set. Injected exceptions restored the pre-operation state. The UnitOfWork's shared connection committed/rolled back as expected, and `BEGIN IMMEDIATE` behavior was exercised without changing production code.

**Remaining risk:** Concurrency behavior was tested at SQLite transaction boundaries, not under production workload, long-running readers, or all repository call paths. Production operations still require a single UnitOfWork boundary for related writes.

### 3.4 Mortality revisions and current projections

**What and why:** Prototyped the proposed immutable mortality-revision/current-projection relationship and the event linkage needed to avoid counting both a compatibility projection and a ledger contribution.

**Setup and expected outcome:** A representative schema linked source daily records, immutable revisions, a current-revision pointer, a compatibility projection, and a population event. Expected: revisions cannot be mutated; the pointer identifies the accepted revision; failed updates leave no partial projection; a source revision maps to at most one ledger contribution; source and event identities remain queryable.

**Actual outcome — PASS:** The current pointer followed the accepted revision. A failed operation left neither a dangling pointer nor a partial projection. The tested unique linkage prevented a revision from contributing more than once, and event-to-source identity remained traceable. Correction behavior used reversal and replacement within a transaction; the compatibility projection was not added as a second ledger contribution.

**Remaining risk:** The schema is a representative PoC, not a finalized production contract. It does not settle actor authority, correction approval, revision acceptance policy, or how every legacy and new daily-record workflow will coordinate.

### 3.5 Transfer integrity

**What and why:** Tested the proposed transfer header with paired movement legs and transactional corrections.

**Setup and expected outcome:** A disposable transfer schema required a header to have one `transfer_out` and one `transfer_in` with matching quantity, effective time, and source/destination flocks before posting. Tests attempted incomplete headers, duplicate legs, mismatched values/endpoints, a failed second-leg insertion, and incomplete/mismatched correction reversals. Expected: invalid transfers cannot post and related writes roll back together.

**Actual outcome — PASS:** Exactly one matching outgoing and incoming leg was required. Duplicate legs and mismatches were rejected. A failure during the second-leg write left no partial transfer. Transfer correction writes affecting both legs were atomic; missing or mismatched reversal legs could not be posted.

**Remaining risk:** The test does not choose same-effective-time calculation precedence, cross-farm authorization, or production idempotency keys. Cross-farm transfers remain disabled per the approved product decisions until identity, authorization, and counterparty controls exist.

### 3.6 Chronology and population invariants

**What and why:** Tested technical feasibility of processing events by effective time, guarding against negative population, and revalidating downstream events after a backdated correction.

**Setup and expected outcome:** A small isolated calculation helper processed event sets with distinct effective times in multiple insertion orders. Other cases included a removal exceeding available population and a backdated correction that invalidated a later balance. Expected: insertion order does not affect unambiguous chronology; invalid negative balances are rejected; downstream balances are revalidated.

**Actual outcome — PARTIAL:** For distinct effective times, permutations produced the same result. Negative balances and a backdated correction that made a later balance invalid were detected. Equal-time events were rejected as unresolved rather than ordered by row ID, insertion sequence, or an invented precedence rule.

**Remaining risk / decision gate:** Product decisions require exact same-boundary netting/precedence to be validated before calculation implementation. This PoC does not establish a business rule or approve calculations.

### 3.7 Farm timezone handling

**What and why:** Tested standard-library conversion of farm-local reporting dates to UTC, effective-dated timezone selection, DST transitions, and ambiguity in local wall times.

**Setup and expected outcome:** `zoneinfo.ZoneInfo` used `America/New_York` reporting dates on DST transition weekends. The test selected timezone history by effective date and round-tripped ambiguous and nonexistent local wall times. Expected: boundaries correspond to local midnight, transition days have their actual elapsed UTC duration, and ambiguous/nonexistent wall times are detected rather than silently guessed.

**Actual outcome — PASS technically:** Local reporting-day boundaries converted to UTC. The tested DST days spanned 23 and 25 hours. Effective-dated selection used the configuration in force for the requested date. Ambiguous and nonexistent wall times were rejected by the prototype resolver.

**Remaining risk / decision gate:** This proves a standard-library technique, not production persistence or the product's exact interpretation of mortality eligibility at a period boundary. Qualified poultry-domain review remains required for operational mortality-period and culling definitions. The product-approved farm timezone decisions remain recorded, but the broader design is still proposed.

### 3.8 Nullable mortality rebuild feasibility

**What and why:** Prototyped rebuilding `daily_records` to make mortality nullable while preserving populated data and dependent schema objects. This is not a production migration.

**Setup and expected outcome:** Disposable databases represented the existing daily-record table, duplicate rows, dependent measurement/correction/review children, indexes, triggers, constraints, foreign keys, and `sqlite_sequence`. The current migration-style approach was tested with foreign keys enabled and `PRAGMA defer_foreign_keys=ON`. A separate controlled protocol disabled foreign keys before `BEGIN IMMEDIATE`, rebuilt and copied the table, checked integrity/foreign keys, committed, and re-enabled foreign keys. An injected failure tested rollback.

**Actual outcome:**

- **Current-runner-style deferred-FK attempt — FAIL:** The rebuild reached commit but failed with a foreign-key constraint error. The transaction rolled back and restored the prior table, rows, and integrity. The current runner requires foreign keys enabled and owns a transaction, so this attempt is not a viable drop-in strategy.
- **Controlled FK-off disposable protocol — PASS as a prototype:** With foreign keys disabled before beginning the transaction, the tested table rebuild preserved every seeded daily-record ID and mortality value, including duplicate reporting dates; child rows and foreign-key definitions; indexes; triggers; constraints; and the `sqlite_sequence` high-water mark. `PRAGMA integrity_check` and `PRAGMA foreign_key_check` passed after commit and FK re-enablement.
- **Failure recovery — PASS:** An injected failure after dropping the original parent table rolled back the transaction and restored the prior schema and data.
- **Empty database copy — PASS:** The representative rebuild path also succeeded on an empty disposable baseline.

**Remaining risk / decision gate — BLOCKED for production:** The successful protocol requires foreign keys to be disabled before its transaction, which the current migration runner does not support as-is. The experiment used a representative schema and seeded data, not a verified copy of every supported deployed schema or all production consumers. The nullable migration remains blocked until a reviewed runner strategy, full-schema/populated-data preservation proof, all-consumer analysis, and cutover acceptance are complete. Do not create or apply migration 0003 based on this PoC.

## 4. Evidence classification

### 4.1 Technically proven within this PoC

- Explicit FK configuration rejects invalid references and transaction rollback restores consistency in the tested SQLite setup.
- A `BEFORE INSERT` immutable-identity collision guard blocks tested `INSERT OR REPLACE` attempts even when recursive triggers are off.
- Shared-connection transactions, `BEGIN IMMEDIATE`, and UnitOfWork commit/rollback behavior work for the tested operation shapes.
- Representative revision/current-projection/event links can be changed atomically without double-counting the compatibility projection.
- A paired transfer can be constrained and corrected atomically in the representative schema.
- Distinct-time chronology, negative-balance detection, and revalidation after the tested backdated correction are feasible.
- Standard-library timezone tools can represent DST-adjusted local-day UTC boundaries and identify ambiguous/nonexistent local wall times.
- A representative nullable-column table rebuild can preserve tested data and dependent schema objects using a controlled FK-off transaction; injected failure rolls it back.

### 4.2 Technically feasible but requiring further engineering

- Applying the trigger pattern consistently to every proposed immutable population entity and all of its unique identities.
- Completing concurrency, idempotency, and repository-level integration tests for the full persistence contract.
- Integrating any FK-off rebuild protocol with the migration runner safely, or selecting and proving another runner-compatible method.
- Validating nullable rebuild preservation against the complete deployed schema, all migration paths, and every application consumer.
- Persisting timezone history and reproducing its effective-date selection through repository/service APIs.

### 4.3 Blocked by unresolved product or poultry-domain decisions

- Same-effective-time netting or precedence for population calculation.
- Qualified interpretation of aggregate mortality eligibility and culling timing.
- Population discrepancy interpretation and escalation.
- Direct/estimated live-count methods and production recommendation thresholds.
- Secure correction decisions and verified actor authority before authentication and roles exist.

### 4.4 Failed or unsafe approaches

- A delete-only append-only trigger is unsafe as the sole protection against `INSERT OR REPLACE` when recursive triggers are off.
- The tested deferred-FK table-rebuild approach fails at commit and is not a safe migration strategy for the current runner.
- The successful FK-off prototype is not automatically production-safe or runner-compatible; it is evidence for further design, not approval to migrate.

## 5. Engineering and product gates remaining

The PoC does not resolve or approve:

- The exact schema, composite foreign keys, trigger coverage, or migration ordering for all proposed entities.
- Same-boundary population calculation semantics.
- Nullable mortality activation, consumer changes, or analytics cutover.
- Exact retention periods or secure correction approvals.
- Qualified poultry-domain/veterinary review for production period definitions and recommendations.
- Full production-data preservation, backup/restore, and rollback acceptance.

Product-owner Decisions 1–23 remain recorded as approvals in the design references, but both references remain proposed and require review. Specialist validation and technical acceptance remain pending. The approved product horizons and capabilities are not reduced by this PoC; cloud/multi-user authentication, sensors, barcode/QR, external integrations, advanced cohorts, materialized balance caches, and permanent retention schedules remain later-roadmap work as previously recorded.

## 6. Recommendation for H1.1.5

Proceed with a narrowly scoped, additive persistence implementation only after human review of the proposed entity contracts and engineering acceptance of the tested FK, immutable-identity, and UnitOfWork patterns across the complete table set. Keep existing daily-record values, IDs, duplicates, and legacy analytics unchanged; do not reconstruct historical movements or introduce nullable mortality in that slice.

Keep population calculation and ledger activation gated on the unresolved same-boundary rule and required qualified poultry-domain review. Treat the nullable mortality rebuild as a separate migration workstream: first agree on a runner-compatible protocol and prove it against a complete populated database copy and all consumers. This PoC does not authorize applying a migration, activating a ledger, or cutting over analytics.
