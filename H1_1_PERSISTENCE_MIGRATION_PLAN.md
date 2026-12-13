# H1.1.2 Population Persistence Design and Migration Readiness Plan

**Status:** PROPOSED — REQUIRES REVIEW; implementation plan only; read-only audit<br>
**Scope:** H1.1 population persistence and migration readiness<br>
**Repository:** `poultryguard-ai-h1-1-worktree`<br>
**Branch verified:** `feat/h1-1-production-data-foundation`<br>
**Domain-design reference:** [H1_1_POPULATION_DOMAIN_DESIGN.md](H1_1_POPULATION_DOMAIN_DESIGN.md) remains **PROPOSED — REQUIRES REVIEW**. Product-owner Decisions 1–23 are recorded as approved on 2026-12-11 and Decisions 24–28 on 2026-12-12 in §9 below; qualified poultry-domain/veterinary validation and engineering acceptance remain pending. These approvals do not approve the broader design, this persistence plan, or any migration. H1.1.1 population model contracts were reviewed and approved as stated in the task.

## 1. Executive recommendation

Recommended sequence for human review, not authorization to migrate:

1. Prepare an additive `0003_population_foundation` migration for population openings, mortality source revisions, movements, counts, transfers and correction lineage. Preserve the existing `daily_records` table and legacy analytics unchanged. Do not backfill historical records. New daily-record workflows must continue to require explicitly reported mortality, including explicit zero.
2. Defer the nullable `daily_records.mortality` change to a separately reviewed migration. Do not enable missing/unavailable mortality until every relevant consumer is status-aware, the SQLite table-rebuild method is proven against the current restricted child references, and the cutover is approved.

The future rebuild is a material technical risk: the current migration runner requires foreign keys enabled and wraps DDL in one transaction. The usual foreign-key-off table-rebuild sequence cannot simply be dropped into the existing runner. A populated-database proof of concept and a reviewed runner strategy are prerequisites; neither safety nor implementation is claimed here.

## 2. Read-only audit findings

### 2.1 Current schema and foreign keys

The initial schema in [connection.py](app/database/connection.py) contains:

- `farms`, `flocks`, and `daily_records`, each with integer autoincrement IDs.
- `flocks.farm_id -> farms.id ON DELETE CASCADE`.
- `daily_records.flock_id -> flocks.id ON DELETE CASCADE`.
- `daily_records.mortality INTEGER NOT NULL DEFAULT 0 CHECK (mortality >= 0)`.
- No uniqueness constraint on `(flock_id, record_date)`; duplicate daily rows can exist through the current `allow_duplicate` path. This existing behavior applies to the legacy workflow; the approved new ledger-managed workflow requires one canonical row per flock and farm-local reporting date without altering historical duplicates or changing legacy behavior before acceptance.

Migration 0001 adds the unique parent key `uq_daily_records_id_flock` on `(daily_records.id, daily_records.flock_id)`. `measurement_observations` uses a composite, restrictive foreign key to that pair. It also restricts deletion of referenced flocks and has an append-only self-supersession link. Migration 0002 adds correction and quality-review tables with `ON DELETE RESTRICT`.

Consequences for the population schema:

- New consequential population rows must use restrictive references to flocks and source records so a farm/flock cascade cannot silently erase ledger history.
- Do not add a global date-level uniqueness rule that rewrites or rejects historical/legacy duplicate rows. New ledger-managed writes must enforce one canonical daily record per flock and farm-local reporting date through a scoped mechanism; preserve multiple legitimate contributions and their provenance without date/quantity deduplication.
- Preserve the composite daily-record key/index and every dependent FK when evaluating the nullable-column rebuild.

### 2.2 Models, repositories and Unit of Work

The approved domain dataclasses and enums are in [models.py](app/database/models.py), and are re-exported by [app/database/__init__.py](app/database/__init__.py). They are immutable contracts; there are no population repositories, population services, or population persistence tables yet.

[repositories.py](app/database/repositories.py) currently:

- Inserts `DailyRecord` rows directly into `daily_records`, validating non-negative mortality.
- Reads daily rows by flock/date or date range using the existing date and ID ordering.
- Returns row dictionaries and exposes a daily-record delete method; it has no population-event or revision write.

[unit_of_work.py](app/database/unit_of_work.py) opens one connection, executes `BEGIN IMMEDIATE`, constructs repositories over that same connection, commits on success and rolls back on exceptions. Repositories injected with that connection do not own or commit it. Population writes should extend this boundary rather than creating independent connections or a parallel transaction framework.

### 2.3 Migration runner, migrations and test conventions

[runner.py](app/database/migrations/runner.py) currently registers migrations 0001 and 0002 after the baseline. It:

- Requires an idle connection with `PRAGMA foreign_keys = ON`.
- Adopts and fingerprints the exact existing baseline schema.
- Runs pending migration DDL and ledger writes inside `BEGIN IMMEDIATE`.
- Validates migrations, checks foreign keys before commit, and rolls back schema and ledger changes on an exception.
- Treats migration definitions/checksums as append-only history; existing migration files and checksums must not be edited.

The migration CLI in [migrate_database.py](scripts/migrate_database.py) requires an initialized database, provides a read-only status command, and creates a new SQLite online backup before applying pending migrations. It refuses to overwrite a backup. Its current verification checks `integrity_check` and row counts for the three baseline tables; it does not independently compare every row or verify population/measurement child-table counts.

Migration definitions in [add_measurement_observations.py](app/database/migrations/versions/add_measurement_observations.py) and [add_correction_quality_review.py](app/database/migrations/versions/add_correction_quality_review.py) provide relevant patterns: explicit versions and checksums, `CHECK`/unique constraints, restrictive FKs, schema validators, indexes, and append-only/no-replace triggers. The measurement correction tables are target-specific and should not be reused as population tables without preserving population-specific target and lineage rules.

Existing tests in [test_migrations.py](tests/unit/test_migrations.py), [test_migration_cli.py](tests/unit/test_migration_cli.py), and [test_unit_of_work.py](tests/unit/test_unit_of_work.py) cover baseline adoption, populated-row preservation, FK validation, migration checksum handling, injected-failure rollback, verified backups, and transaction rollback. The migration runner refuses a blank uninitialized database; “empty database test” below means an initialized baseline with no farm/flock/daily rows.

### 2.4 Current mortality consumers

| Consumer | Current behavior | Persistence/cutover implication |
|---|---|---|
| `DailyRecord` in [models.py](app/database/models.py) | `mortality: int = 0`; cannot represent unknown. | Keep this compatibility contract until the separately reviewed nullable migration and consumer update. |
| [DailyRecordRepository](app/database/repositories.py) | Validates and inserts the numeric value; daily reads return `SELECT *`, including the field. | Add revision/event persistence through repositories sharing the Unit of Work; do not silently change the current row-read shape before consumer review. |
| [FarmService.create_daily_record](app/services/farm_service.py) | Defaults mortality to zero, sums existing row values, and rejects values exceeding initial count minus prior mortality. | A default zero does not prove explicit reporting. Before revision writes are enabled, the entry path must require an explicit reported value/zero confirmation and create the row and revision atomically. |
| [AnalyticsService](app/services/analytics_service.py) | Summarizes total/cumulative mortality and remaining flock size from `initial_count - sum(daily_records.mortality)`. `_number(None)` becomes `0.0`. | Legacy calculations are not status-aware and must remain unchanged until a separately approved cutover. NULL cannot be enabled while this path remains active for the relevant data. |
| [Streamlit daily-record and analytics UI](app/frontend/main.py) | Mortality input is a number input defaulting to zero; daily rows, summary cards, charts and metrics tables consume the numeric value. | Update every display/input/export path before enabling missingness. Missing must render as unknown/incomplete, not zero or `int(None)`. |
| [MeasurementObservationService](app/services/measurement_observation_service.py) and its correction service | Can create/correct a separate `measurement_observations` record with metric name `mortality`; it verifies linked daily-record identity/date but does not update `daily_records.mortality`. | This is separate provenance, not a population event or automatic substitute for `DailyRecordMortalityRevision`. Do not backfill or count it as a second mortality source without an approved source-of-truth decision. |
| Tests and scripts | Analytics/service tests assert existing integer-based behavior; some tests use local minimal schemas. Migration tests seed zero/non-zero daily values. | Preserve legacy regression fixtures; add explicit migration and consumer-coverage tests rather than silently changing old expected results. |

The repository-wide Python-source search found no other application code path directly calculating population from the daily mortality field. The `measurement_observations` mortality metric is a distinct record path; it does not currently feed `AnalyticsService`.

## 3. Proposed relational schema

Names and storage types below are proposals. Use `TEXT` UUID-like identifiers for new immutable event/revision/request IDs and `INTEGER` for existing flock/daily-record IDs. Use `CHECK(typeof(quantity) = 'integer' ...)` in addition to Python validation because SQLite affinity alone does not reject every fractional input. All consequential FKs should use `ON DELETE RESTRICT`.

### 3.1 Core entities

| Proposed table | Key fields and relationships | Required constraints |
|---|---|---|
| `farm_reporting_timezone_history` | `timezone_setting_id` PK; `farm_id` FK; explicitly configured IANA timezone identifier; effective date/time and `recorded_at_utc`; source/actor attribution. | Non-empty valid timezone and attribution identifiers; unique `(farm_id, effective_from_utc)`; append-only. Every farm must have a timezone effective at population-ledger activation; existing farms may remain unconfigured while inactive. Preserve effective-dated history and the timezone used for each derived reporting period. Reporting dates use the farm-local calendar; convert selected boundaries to UTC using timezone rules and account for DST. Never infer a timezone from the computer, server or location, or assign one retrospectively to historical records. |
| `population_opening_bases` | `opening_id` PK; `flock_id` FK; non-negative `opening_population`; basis type (`new_flock_zero`, `observed_count`, `documented_record`, or `legacy_derived`); activation effective time; recording time; calculation version; approval reference; evidence and limitations. | Whole integer `>= 0`; `new_flock_zero` requires zero and is distinct from the first initial-placement event; an existing flock requires a documented basis at its activation boundary. Apply the relevant evidence and approval requirements. A `legacy_derived` basis retains source records, calculation version and known limitations and is never labelled a verified physical count. Immutable. Never equate an opening basis with an initial placement. |
| `population_opening_basis_sources` | Child rows keyed by `(opening_id, source_kind, source_record_id)`; FK to opening basis. | Preserve heterogeneous source record IDs as provenance. Do not claim a polymorphic source ID is a relational FK to every possible source table. No historical sources are inferred. |
| `daily_mortality_aggregate_revisions` | `revision_id` PK; `daily_record_id` FK; `revision_number`; date-only `record_date`; aggregate reported value/status; recording time; source/actor attribution; optional `predecessor_revision_id`; reporting timezone and UTC period bounds; aggregation-policy version; manifest hash. This is the persistence mapping of the existing `DailyRecordMortalityRevision` domain contract. | Unique `(daily_record_id, revision_number)` and `(daily_record_id, revision_id)`; composite self-FK `(daily_record_id, predecessor_revision_id)` to the same daily record’s aggregate revision; at most one root per daily record via a unique partial index on roots; unique non-NULL predecessor to prevent forks. A trigger/transaction check requires the root to be revision 1 and every successor to be exactly predecessor number + 1, with the same daily record and matching `record_date`. Status/value pair is `reported` with integer `>= 0` (including zero), or `missing`/`unavailable` with NULL. Period bounds are both NULL or both valid aware UTC values with start < end and an explicit timezone. Append-only/no-replace. Individual source assertions remain in `daily_mortality_contributions` and `daily_mortality_contribution_revisions`. |
| `daily_record_mortality_current` | `daily_record_id` PK/FK; `revision_id`; composite FK to `(daily_record_id, revision_id)` on `daily_mortality_aggregate_revisions`. One row exists for each managed daily record whose revision workflow is active; old historical rows have no current pointer. | This is a mutable current-aggregate-pointer/projection table, not history. Its `revision_id` must reference `daily_mortality_aggregate_revisions.revision_id`, and the composite relationship must prove that both fields belong to the same daily record. Every transition is backed by an immutable aggregate revision and, for corrections, its decision. One current pointer per managed daily record. A guarded pointer advance must be to the root or direct successor and, after correction, the revision authorized by that decision. The transaction synchronizes `daily_records.mortality` from the pointed aggregate in the same transaction: reported values, including zero, project as that value; missing/unavailable project as NULL only after the nullable migration gate. Direct edits that disagree with the current aggregate are rejected. |
| `population_transfers` | `transfer_id` PK; source/destination flock FKs; positive quantity; shared effective instant; recorded time; source/counterparty references; idempotency key and payload identity. | Distinct flocks; positive whole quantity; unique idempotency identity; both endpoint references restrictive. Header is append-only. Cross-farm authorization remains feature-gated. |
| `population_transfer_postings` | `transfer_id` PK/FK; posted-at time and actor/source attribution. An immutable posting marker distinguishes a complete transfer from an incomplete header/leg set. | Insert only after exactly one `population_events` row with `event_kind='transfer_out'` and one with `event_kind='transfer_in'` exist and match the header’s transfer ID, quantity, effective time, source flock and destination flock. Legs cannot be added after posting. Population calculations ignore transfers without a posting marker. |
| `population_events` | `event_id` PK; `flock_id` FK; `event_kind` (the sole event/transfer-leg discriminator); positive quantity; precision; exact instant or period start/end; `reporting_date` and `reporting_timezone` for period precision; direction for reconciliation adjustments; source/provenance/actor; optional daily-record/revision link; optional `transfer_id`; optional `correction_decision_id`; optional `reversal_of_event_id`; idempotency identity. | `event_kind` uses the domain enum values: `initial_placement`, `transfer_in`, `transfer_out`, `mortality`, `culling`, `sale`, `other_removal`, `reconciliation_adjustment`, `reversal`. Transfer kinds require a non-NULL `transfer_id` and counterparty; all other kinds require NULL transfer fields. No separate `leg_kind` column exists; the repository maps the domain dataclass's `kind` property to this `event_kind` column. A unique partial index on `(transfer_id, event_kind)` for transfer kinds permits at most one `transfer_out` and one `transfer_in` per transfer; a posting check requires exactly one of each. Exact-instant rows have only an aware UTC `effective_at` and no period metadata. Period rows have both bounds, date and timezone, and no invented exact instant. Adjustment kind requires increase/decrease; other kinds reject adjustment direction. A linked daily mortality event must have composite FKs to the exact `(daily_record_id, flock_id)` and `(daily_record_id, revision_id)`, plus a trigger/transaction check that `record_date`, reporting-period bounds, timezone and positive quantity match that revision. A reversal requires an FK to its exact target event, uses the same flock, quantity and effective bucket with the inverse effect, and is unique per target; non-reversal kinds reject `reversal_of_event_id`. A replacement references the approved correction decision. Positive whole quantity; append-only/no-replace. |
| `population_count_observations` | `observation_id` PK; `flock_id` FK; optional whole count; status; aware `observed_at` when observed/estimated; recorded time; method; farm-local reporting date/timezone; source, actor, coverage, evidence and notes. | Observed/estimated requires a whole count including zero; missing/unavailable requires NULL; invalid remains explicitly invalid and is not a valid zero. Count observations have no population effect. Append-only/no-replace. |
| `population_correction_requests` | `request_id` PK; exactly one target among an exact event ID, transfer header ID, or mortality revision ID; original value/status snapshot where relevant; proposed replacement; reason; requester; request/recorded timestamps; idempotency identity. | Target FKs are restrictive; a `CHECK` requires exactly one target; reason is non-empty; duplicate request identity is handled without `REPLACE`. A transfer correction targets one exact header and proposes a complete paired effect. |
| `population_correction_decisions` | `decision_id` PK; unique `request_id` FK; approved/rejected/invalidated outcome; reason; reviewer and decision/recorded timestamps; old/new mortality revision references when applicable. | At most one terminal decision per request. An approved decision identifies the exact target and replacement revision where applicable. A reversal references the exact target event and approved decision; a replacement event references that same approved decision. The decision must not reference resulting event IDs, avoiding a circular FK; the Unit of Work verifies all required event effects before commit. |

### 3.2 Relationship and event representation

- Use `population_events.event_kind` as the sole transfer-leg discriminator; there is no `leg_kind` column. A transfer leg must have `event_kind='transfer_out'` or `event_kind='transfer_in'` and a non-NULL `transfer_id`; non-transfer kinds must have NULL transfer fields. A unique partial index on `(transfer_id, event_kind)` for those two kinds allows at most one of each leg per transfer, while the posting marker requires exactly one of each. The posting trigger matches the out-event to the header’s source flock and the in-event to its destination flock, with equal quantity and effective time.
- Each transfer event stores `counterparty_flock_id` with a restrictive FK: an out-event uses the header’s source flock as `flock_id` and destination as counterparty; an in-event uses the destination as `flock_id` and source as counterparty. The posting trigger validates both endpoint pairs.
- `population_events.flock_id` references `flocks.id`. `population_opening_bases`, count observations and both transfer endpoints also reference flocks with restrictive deletion.
- A new daily record has at most one revision root, revision 1, when the new workflow is enabled. Each successor references the immediately previous revision of the same daily record and increments its number by exactly one. Database FKs/unique indexes plus a trigger and an in-transaction head check prevent cross-record predecessors, forks, gaps and duplicate roots. A trigger also requires revision `record_date` to equal the linked daily row’s date. Historical daily records can have no revision chain.
- For new ledger-managed writes, maintain one canonical `daily_records` row per flock and farm-local reporting date; corrections append immutable mortality revisions to that row instead of creating competing daily records. Preserve historical duplicates exactly, retain legacy behavior until the new workflow is separately implemented and accepted, and do not deduplicate on matching dates or quantities. The scoped enforcement mechanism remains a technical design prerequisite; do not impose an unconditional uniqueness rule that changes historical or legacy behavior.
- Preserve the identity and provenance of multiple legitimate mortality contributions associated with a canonical daily record. The selected storage/aggregation design must ensure each contribution affects the ledger once and never count both component contributions and their aggregate/revision/event. Resolve this technical representation before implementing the ledger-managed daily-record path.
- For revision-managed rows, `daily_record_mortality_current` is the authoritative pointer to the current accepted aggregate revision in `daily_mortality_aggregate_revisions`; `daily_records.mortality` is only that aggregate's compatibility projection. Append an aggregate revision, approve any correction, advance the pointer and synchronize the projection in one Unit-of-Work transaction. The composite FK requires `(daily_record_id, revision_id)` to match the same aggregate revision. Proposed database triggers reject a pointer to a different daily record, a non-successor, an unapproved corrected revision, or a projection that disagrees with the pointed aggregate status/value; the pointer trigger updates the projection from the revision so they cannot be independently written. The exact trigger design must be validated on the target SQLite version. No consumer may observe a partially updated pointer/projection.
- A daily mortality event has composite FKs to the exact daily row/flock and revision/daily-row pair. A trigger or the single repository command must additionally prove that record date, period bounds, timezone and reported quantity exactly equal the referenced revision, that the revision is reported and positive, and that the flock is enrolled and the period is within its active boundary. A partial unique index on the revision source link prevents duplicate ledger contributions. A reported zero creates no event.
- Represent each posted transfer with one header and two `population_events` rows (`event_kind='transfer_out'` and `event_kind='transfer_in'`) referencing that header; these event rows are the legs, so a separate leg table would duplicate quantity/time fields. Enforce the unique partial `(transfer_id, event_kind)` index for transfer kinds. Insert an immutable posting marker only after a trigger verifies exactly one matching out-event and one matching in-event, equal transfer ID/quantity/effective time, and correct source/destination flocks. Only a transfer with that marker is posted and included in balances. The header, both legs and marker are created in one Unit-of-Work transaction; an incomplete transaction is rolled back, and an incomplete committed header is never treated as a completed transfer.
- Define movement effect as a derived value, never a signed input: `initial_placement` and `transfer_in` add `quantity`; `transfer_out`, `mortality`, `culling`, `sale` and `other_removal` subtract it; `reconciliation_adjustment` adds or subtracts according to its required direction. A `reversal` stores a positive quantity equal to its exact target’s quantity and a required `reversal_of_event_id`; its calculated effect is the mathematical inverse of the target’s derived effect. It must match the target flock and effective bucket exactly (same instant for exact events; same period bounds/date/timezone for period events). The reversal’s `recorded_at` is the actual correction recording time, not a rewritten historical timestamp. A reversal of a reversal, if permitted by the approved correction policy, derives its effect recursively and remains subject to the one-reversal-per-target and acyclic-link constraints.
- Keep original, reversal and replacement rows immutable for audit. In an effective-time calculation at a given as-recorded cutoff, once an accepted reversal exists by that cutoff, mark its exact target neutralized and exclude both the target and the reversal-control row as independent movements; include a positive replacement linked to the approved decision. Before the reversal’s recorded time, the as-recorded reconstruction still includes the original. This prevents double counting while preserving the original evidence; summing the exact inverse pair would be arithmetically equivalent only when both occupy the exact same effective bucket, but is not the selected active-event calculation rule.
- A correction targeting a revision with no linked population event still appends its successor revision and updates the compatibility projection transactionally, but creates no event reversal/replacement. A linked event correction targets and reverses that exact event at the same effective bucket with the same flock and quantity and the inverse effect; a unique target key allows at most one accepted reversal. A replacement exists only for a positive corrected value and references the approved decision. A zero/missing-to-positive correction creates an event only within an enrolled flock’s active ledger boundary. The decision, reversal and replacement are committed or rolled back together.
- For a transfer correction, the two reversal events target the exact original `transfer_out` and `transfer_in` event IDs and share the same approved correction decision. Their derived effects are the inverse of their respective legs, with matching flock, positive quantity and effective bucket. The calculation neutralizes neither original leg unless both reversals are present and validated as one atomic correction; a replacement transfer contributes only after its own complete posting marker exists. The Unit of Work commits or rolls back both reversals and any replacement pair together.
- Discrepancy cases and immutable report snapshots/manifests are later persistence slices, dependent on approved calculation/query semantics. Deferring those tables here does not remove those product capabilities.

### 3.3 Indexes and uniqueness

At minimum, validate indexes for:

- `population_events(flock_id, effective_at, event_id)` and `(flock_id, recorded_at)`; add a period-end index or equivalent query path for period-precision rows.
- Unique source linkage on `population_events(daily_record_id, mortality_revision_id)` for original/replacement source movements; unique idempotency scope for events and transfer headers.
- `daily_mortality_aggregate_revisions(daily_record_id, revision_number)`, a unique non-NULL `previous_revision_id`, and lookup by the `daily_record_mortality_current` chain head.
- `population_transfers(source_flock_id, effective_at)` and `(destination_flock_id, effective_at)`; unique partial `(transfer_id, event_kind)` on event rows, restricted to `event_kind IN ('transfer_out', 'transfer_in')`.
- `population_count_observations(flock_id, observed_at)` and `(flock_id, reporting_date)`.
- `population_opening_bases(flock_id, effective_at)` and timezone history `(farm_id, effective_from_utc)`.
- Correction target/request time and decision/request lookups.
- Unique partial indexes for one revision root per daily record and at most one reversal per target event; unique current-revision pointer per daily record.

Do not add a global uniqueness rule that would alter historical duplicates or merge daily rows by matching date/quantity. Scope enforcement of the canonical-row rule to new ledger-managed writes; its exact mechanism remains a technical prerequisite.

### 3.4 Append-only and SQLite replacement behavior

SQLite `INSERT OR REPLACE` can delete a conflicting row and insert a replacement; delete triggers for that implicit delete run only when `PRAGMA recursive_triggers` is enabled. Do not rely solely on an append-only `BEFORE DELETE` trigger. For every immutable table, add `BEFORE INSERT` collision guards that raise `ABORT` for an existing primary key or any immutable unique identity (including source, predecessor, idempotency, posting and reversal keys), as well as `BEFORE UPDATE` and `BEFORE DELETE` guards. Also configure and assert `PRAGMA recursive_triggers = ON` on every relevant application write and migration connection if delete triggers are part of the defense. Direct-SQL tests must verify the setting and attempt `INSERT OR REPLACE`, `UPDATE` and `DELETE` against rows colliding on each relevant unique key; the original row and its lineage must remain unchanged.

## 4. Transaction, repository and idempotency contract

Extend the existing `UnitOfWork`, not a parallel transaction layer. Proposed repositories should receive the `UnitOfWork.connection` and never commit or close it. The write command uses the existing `BEGIN IMMEDIATE` boundary for validation plus inserts:

1. Validate source flock/opening boundary, the canonical daily-record identity for the flock and farm-local reporting date, exact revision identity, date/period consistency, status/value, and current chronological eligibility inside the transaction.
2. Resolve or create the single canonical daily record for a ledger-managed flock/date; preserve provenance for every legitimate mortality contribution and ensure the canonical source/revision and applicable population event include each contribution exactly once. Do not create a competing daily row for a contribution. Corrections append immutable revisions to the canonical row. A non-enrolled flock or pre-activation revision remains source history and creates no ledger event. A zero revision creates no event. The exact contribution storage/aggregation representation must be resolved before implementation.
3. For corrections, persist request/decision, append the successor revision, update the compatibility projection, and create only the applicable reversal/replacement events in the same transaction. Transfer headers and both legs also commit or roll back together.
4. On any failure, raise and let Unit-of-Work rollback all writes. Do not catch a constraint failure and return a success-shaped response.

Persist a scoped idempotency key plus normalized payload identity/hash. Same-key/same-payload retries return the existing result; same-key/different-payload is a visible conflict. Source revision number uniqueness and unique event-to-revision linkage are database backstops, not substitutes for service validation. Historical duplicates remain unchanged and legacy behavior remains in place until accepted cutover; the ledger-managed new workflow must maintain one canonical row per flock/farm-local date.

### 4.1 Chronological population invariant

Every accepted effective-time reconstruction must have a non-negative running balance at every defined chronological point, not merely a non-negative final total. A new backdated movement or correction approval must revalidate the affected flock from the earliest changed effective point through the present; a transfer or transfer correction must revalidate both flocks atomically. Use `BEGIN IMMEDIATE` so concurrent writers cannot pass validation against the same stale balance. Reject the whole command if any required balance becomes negative.

Do not order equal timestamps by insertion order, rowid or database ID. Exact-time movements and completed period-precision mortality use deterministic semantic buckets; aggregate daily mortality becomes eligible at its period end. Exact-time movements on that boundary follow a reviewed policy. Transfers are atomic across source and destination and cannot supply birds through arbitrary leg ordering. Product Decision 7 approves order independence and atomicity; exact same-boundary precedence/netting remains an engineering and relevant domain-validation gate before calculation behavior is implemented.

## 5. Legacy mortality coexistence and NULL cutover

### 5.1 Additive population stage

The first population migration must not rebuild or alter `daily_records`. Preserve every legacy ID, exact mortality value, duplicate row, and existing analytics output. Create no historical source revisions or population events. New ledger-managed daily-record workflows must maintain one canonical row per flock and farm-local reporting date; corrections append immutable revisions rather than competing rows. Preserve provenance for multiple legitimate contributions and ensure each contributes to the ledger once. Keep existing legacy behavior unchanged until the new workflow is separately implemented and accepted. New daily-record workflows may begin a revision chain only for rows created after the approved feature cut-in; all new paths, enrolled or not, must require explicitly reported mortality including explicitly confirmed zero.

The current UI’s `number_input(..., value=0)` and `FarmService.create_daily_record(..., mortality=0)` cannot establish that an untouched zero was explicitly reported. Make explicit reporting a prerequisite to revision writes; do not infer it from the stored default. For an enrolled flock, a positive revision within the active ledger period creates one linked event; for non-enrolled/pre-activation rows it does not. Do not count both the compatibility column and its linked event in one ledger calculation.

The initial population migration may define `missing`/`unavailable` revision states with NULL values in the source-revision table, but they must remain unwritable while the compatibility column is non-NULL and relevant consumers remain legacy-only. Add a relational guard that rejects a missing/unavailable revision unless the linked compatibility projection is NULL; application feature gating must also remain closed. Historical rows with no revision stay of unknown provenance and are never automatically classified as zero/missing.

### 5.2 Future nullable-column migration

The separate nullable migration is required because `daily_records.mortality` is currently `NOT NULL DEFAULT 0`; a missing value must not be represented by that default. The migration must:

- Rebuild the table definition so `mortality` is nullable and has no implicit zero default, retaining each existing `daily_records.id` and every exact prior mortality value and other column value.
- Preserve the parent key, all child FKs and referential actions, indexes (especially `uq_daily_records_id_flock`), triggers, constraints, and relevant `sqlite_sequence` high-water mark. Preserve existing `measurement_observations`, correction requests, decisions and review records that reference the daily-row graph.
- Add no historical source revisions, statuses, events or inferred timestamps; pre-existing zero values remain unchanged and ambiguous.
- Allow the compatibility projection to be NULL only when its current approved mortality revision is missing/unavailable. Consumers must read revision status and render NULL as unknown/incomplete, never coerce it to zero.
- Validate exact pre/post row snapshots, IDs, values, object definitions, `PRAGMA integrity_check` and `PRAGMA foreign_key_check` on disposable copies before commit/cutover.

**Technical gate:** The current runner enforces foreign keys before starting its single migration transaction. A standard SQLite parent-table rebuild often relies on temporarily disabling FK enforcement, while the existing `measurement_observations` table has restrictive composite references to `daily_records`. Do not assume `PRAGMA defer_foreign_keys` or a simple rename/drop sequence is safe for these populated references. Before approving this migration, prototype the exact approach on a populated copy containing observation, correction and review history. Either prove a runner-compatible rebuild with FKs enabled, or design and separately review the narrow migration-runner protocol needed for this table rebuild. Require child preservation, in-transaction rollback evidence, and successful FK checks before accepting the method. If these conditions are not met, keep the nullable migration blocked.

### 5.3 Consumer and analytics gate

Before any missing/unavailable writes are enabled, update and test every relevant consumer:

- `DailyRecord` typing, repository serialization and daily-record validation.
- `FarmService` population validation and all direct callers.
- `AnalyticsService` summaries, cumulative metrics, remaining population and `_number(None)` behavior.
- Streamlit daily-entry controls, record tables, KPI cards, charts, analytics tables, and any exports/reporting output.
- Any other Python or non-Python reader of the database column.

Deploy status-aware handling with the missingness gate still closed. Then apply the reviewed nullable migration, verify historical outputs remain unchanged, obtain explicit cutover acceptance, and only then enable missing/unavailable submissions. The separate `measurement_observations` mortality metric and its correction workflow must not be silently treated as a replacement for, or duplicate of, the daily-record source revision.

## 6. Migration sequence and dependencies

1. **Close `0003` engineering schema decisions:** Implement the approved product policies; resolve the technical representation/validation of effective-dated timezone history, UTC timestamp serialization/precision, opening-basis evidence fields, event precision constraints, and revision-to-legacy projection contract. The period-end eligibility policy is approved, while exact operational period interpretation requires qualified review before calculations. Persisted columns/checks cannot rely on implicit defaults.
2. **Prove migration preflight:** Use the migration CLI’s read-only status and an independently verified new backup. Do not edit the existing baseline or migration 0001/0002 checksums. Register only a new next-version migration after 0002.
3. **Apply additive population schema:** Create all proposed first-stage tables: `farm_reporting_timezone_history`, `population_opening_bases`, `population_opening_basis_sources`, `daily_mortality_aggregate_revisions`, `daily_record_mortality_current`, `population_transfers`, `population_events`, `population_transfer_postings`, `population_count_observations`, `population_correction_requests` and `population_correction_decisions`. Add the specified indexes, FKs, checks, triggers, posting guards and append-only/no-replace protections. Leave `farms`, `flocks` and `daily_records` definitions unchanged. Do not backfill. No second physical aggregate-revision table named `daily_record_mortality_revisions` is created.
4. **Validate and deploy persistence:** Add repositories and Unit-of-Work registration for the core tables; introduce explicit daily mortality reporting and transactional revision capture; keep missing/unavailable application writes blocked; no population analytics/UI cutover is part of this stage.
5. **Rehearse empty and populated migration:** Run all schema and preservation tests below, including rollback injection and all current child relations. Run `foreign_key_check` and `integrity_check`.
6. **Implement nullable migration only after gate closure:** Update all relevant consumers first, prove the rebuild strategy, rehearse backup/restore, preserve historical outputs, obtain acceptance, then apply the separately versioned nullable migration and enable missing/unavailable handling.
7. **Defer feature-specific behavior:** Keep cross-farm transfers disabled until authentication, authorization and counterparty controls are implemented and tested; defer secure correction approvals until a trusted identity boundary exists. Discrepancy workflows, report snapshots, sensors and integrations remain gated by their relevant specialist/engineering prerequisites. This staging does not remove or narrow the approved 16-capability product vision or its three development horizons.

## 7. Required migration and preservation tests

### 7.1 Additive `0003` tests

- Apply to an initialized empty baseline and a populated copy; verify registration, checksum, schema validator, rerun idempotency, indexes, trigger definitions, FKs, checks and `foreign_key_check`.
- Assert the complete first-stage table manifest matches §6 step 3, including `population_opening_basis_sources`, `daily_record_mortality_current` and `population_transfer_postings`; test their declared FKs, uniqueness and append/update/delete guards.
- Verify ledger activation requires an explicitly configured IANA timezone effective at activation, while an existing unactivated farm may remain without one. Verify effective-dated timezone history, farm-local reporting dates, UTC boundary conversion across DST transitions, and no inferred timezone or timestamp assignment for historical records.
- Verify a new flock’s zero opening basis is separate from its first initial-placement event; existing-flock activation requires a documented basis of an approved type and applicable evidence/approval. Verify a `legacy_derived` basis preserves its source records, calculation version and limitations and is not labelled a verified physical count.
- Seed multiple farms/flocks, same-date duplicate daily rows, zero/nonzero mortality, measurement observations, correction/quality-review history and existing migration-ledger rows.
- Snapshot all legacy IDs and values before migration; assert every farm, flock, daily row, mortality value and measurement/correction row remains identical afterward.
- Verify no legacy revisions or population movements are created, including no automatic conversion of historical daily records; zero, positive, missing and unavailable value/status constraints behave as specified and missingness remains gated by the non-NULL compatibility projection.
- Reject orphaned source revisions, a predecessor from another daily record, non-sequential numbers, duplicate roots, revision forks/gaps, a revision date not matching its daily row, and invalid status/value pairs.
- Reject mortality events whose daily-record, flock and revision composite FKs do not identify the same source; reject mismatched source date, period bounds, timezone, status or quantity. Verify a reported zero cannot create an event and one positive revision cannot create duplicate events.
- Verify current-revision pointer and `daily_records.mortality` projection are synchronized atomically for new rows and approved corrections. Direct projection changes inconsistent with the current revision fail. Inject a failure between revision/pointer/projection writes and assert the whole transaction rolls back.
- Reject non-positive/fractional movement quantities, missing adjustment direction, invalid reversal targets, duplicate reversals and replacement events without the referenced approved decision.
- Verify append-only protection with direct SQL on fresh production-style connections: assert `PRAGMA recursive_triggers` is enabled where required; attempt UPDATE, DELETE, and `INSERT OR REPLACE` conflicts on each immutable table’s primary and other unique identities; assert each fails and the original row, revision chain, source link and event lineage are unchanged.
- Inject failure after each schema-creation/ledger stage and verify the migration runner rolls back DDL and migration ledger rows.

### 7.2 Unit-of-Work and write-path tests

- Assert every new population repository receives the same Unit-of-Work connection and performs no independent commit.
- Verify daily row plus revision plus applicable event either all commit or all roll back when a write/constraint fails.
- Verify idempotent retry returns the prior source/event result and conflicting reuse of a key fails. Historical duplicate rows remain unchanged; new ledger-managed writes maintain one canonical row per flock/farm-local date, and corrections append revisions to that row. Preserve each legitimate contribution’s provenance and prove it affects the ledger exactly once; do not deduplicate by matching date or quantity or count both components and the aggregate.
- Verify zero mortality creates a source revision but no movement; non-enrolled and pre-activation revisions create no ledger movement; positive active-period source creates exactly one event.
- Verify opening-basis source rows retain their opening FK and provenance identity; verify the approved opening-basis types, new-flock zero/placement separation, documented existing-flock activation basis, and legacy-derived source/version/limitations requirements.
- Verify transfer header plus exactly one event with `event_kind='transfer_out'` and one with `event_kind='transfer_in'` are atomic. The partial unique index rejects a second leg of either kind for the same transfer; posting is refused unless both kinds match the transfer ID, quantity, effective time and source/destination flocks. Unposted/incomplete transfers never affect a balance, and no leg can be added after posting.
- Verify a correction request identifies the exact target event/revision/transfer; at most one accepted reversal targets an event; each reversal stores the target’s positive quantity and computes the exact inverse effect in the same flock and effective bucket. Verify effective-time calculations neutralize the original and its reversal-control row once accepted, while as-recorded calculations before approval retain the original. Positive replacement events reference the approved decision; zero corrections create no replacement.
- Cover reversals of both positive and negative ordinary movements and both reconciliation-adjustment directions; assert the reversal quantity remains positive, the effect is the exact inverse, and target flock/effective bucket must match.
- Verify transfer corrections reverse the exact original out/in event IDs with matching quantity, flock and effective bucket, exactly once each, in one transaction; force failure on the second reversal/replacement leg and assert neither original leg is partially neutralized, neither approval becomes visible, and neither flock’s calculated balance changes.
- Verify request/decision/revision/event relationships are acyclic; one terminal decision per request; correction outcomes obey linked-event versus no-linked-event rules.
- Verify running population never becomes negative at a defined chronological point. A backdated event that makes any later balance negative is rejected and leaves history unchanged; a valid backdated event causes all later balances to be recomputed.
- Evaluate event insertion permutations and database-ID permutations for identical results. Cover exact-time movements, completed period mortality at period end, exact-time movements at the same boundary, atomic transfers, and corrections approved after later events. Assert that results do not depend on insertion order or row ID and that no same-boundary policy is implemented before its validation gate is closed.

### 7.3 Nullable rebuild tests

- Run on an empty initialized database and a populated copy containing all currently supported child references, including measurement correction/review history and every new population table.
- Compare all original `daily_records` IDs, columns and exact values before/after; verify duplicate rows survive and the autoincrement high-water mark is not reduced.
- Confirm indexes, triggers, constraints and child FK definitions/actions match expected schema; run `integrity_check` and `foreign_key_check`.
- Verify existing analytics fixture outputs remain identical until cutover; after consumer changes, verify missing/unavailable yields unknown/incomplete and explicit zero remains numeric zero.
- Inject failure at each table-copy, replacement, index/trigger recreation and validation point; prove transaction rollback leaves the pre-migration schema and rows intact.
- Restore the verified pre-migration backup into a separate disposable path and repeat row-count, exact-value and integrity checks.

## 8. Backup, rollback and restoration

Use the existing explicit migration CLI flow: status first, then apply with a new backup destination. Never overwrite an existing backup. Stop or quiesce application writers during production migration. Keep the verified backup until post-migration validation and release acceptance complete.

The current CLI verifies baseline row counts and SQLite integrity for its backup. For population migrations, add explicit independent verification of population/measurement table counts and source snapshots rather than assuming baseline counts prove all history was preserved. Capture pre-migration schema objects and representative row/value digests in tests.

Migration rollback handles a failed in-transaction migration; it is not a replacement for backup restoration after a successful but unacceptable cutover. Restoration must be an explicit, reviewed operational action: preserve the failed database separately, restore only the identified verified backup to the approved database path, reopen with foreign keys enabled, and verify migration status, row snapshots, `integrity_check`, `foreign_key_check` and application-level reads. No destructive migration or automatic history deletion is proposed.

## 9. Decisions and blockers

### Product-owner approved decisions

**Approval dates: 2026-12-11 and 2026-12-12.** Decisions 1–23 below are **PRODUCT-OWNER APPROVED** as of 2026-12-11; Decisions 24–28 are **PRODUCT-OWNER APPROVED** as of 2026-12-12. These approvals do not approve the domain design as a whole, this persistence plan, any schema or migration, or pending specialist/engineering validations.

1. **PRODUCT-OWNER APPROVED — Opening population:** New flock starts at zero; initial placement is a separate event. Existing flock requires a documented activation basis. `observed_count`, `documented_record` and `legacy_derived` are supported types. Legacy-derived bases preserve evidence, calculation version and limitations and are never represented as verified physical counts.
2. **PRODUCT-OWNER APPROVED — Farm timezone:** Explicit IANA timezone before ledger activation; local-calendar reporting dates and UTC reporting-period boundaries; preserve timezone history; never infer historical zones. Existing farms need not activate immediately.
3. **PRODUCT-OWNER APPROVED — Duplicate daily records:** Preserve historical duplicates unchanged. New ledger-managed workflows maintain one canonical row per flock/local date; corrections append immutable revisions; preserve legitimate individual contribution provenance and include each once; never deduplicate by matching date/quantity; keep legacy behavior until the new workflow is accepted.
4. **PRODUCT-OWNER APPROVED — Mortality reporting:** Require explicitly reported mortality, including confirmed zero; untouched default zero is not confirmation. Missing/unavailable remains disabled pending the separate nullable migration.
5. **PRODUCT-OWNER APPROVED — Ledger activation:** Explicit activation boundary per enrolled flock; no automatic historical movement reconstruction; pre-activation history may support a documented opening basis only.
6. **PRODUCT-OWNER APPROVED — Mortality timing:** Daily aggregate eligible at period end; never invent exact death time; exact period interpretation remains subject to qualified poultry-domain review.
7. **PRODUCT-OWNER APPROVED — Simultaneous events:** Results cannot depend on database ID, insertion order or arbitrary row ordering; related transfers/corrections are atomic; validate exact same-boundary netting/precedence before calculation implementation.
8. **PRODUCT-OWNER APPROVED — Bird counts:** Keep observed counts separate from calculated population; label estimates; capture method, observed time, recorded time and limitations; no automatic adjustment to match an observation.
9. **PRODUCT-OWNER APPROVED — Transfers:** One header plus exactly two matching movement events (`transfer_out` and `transfer_in`), matching quantity/time/endpoints, committed or rolled back together; partial transfers are separate movements.
10. **PRODUCT-OWNER APPROVED — Cross-farm transfers:** Disabled until authentication, authorization and counterparty controls exist; same-farm functionality may be developed first.
11. **PRODUCT-OWNER APPROVED — Corrections:** Preserve originals; exact target and reason; pending requests do not affect population; approved correction uses reversal/replacement; transfer legs reverse atomically; no reversal-of-reversal behavior without separate review.
12. **PRODUCT-OWNER APPROVED — Correction authority:** Do not claim verified identity, independent review or privileged approval before authentication/roles; defer secure approval workflows until a trusted identity boundary exists.
13. **PRODUCT-OWNER APPROVED — Mortality and culling:** Keep distinct event types.
14. **PRODUCT-OWNER APPROVED — Other removals:** Require reason and provenance; no unexplained balancing entries.
15. **PRODUCT-OWNER APPROVED — Flock closure:** Preserve consequential history through deactivation/archive; reopening requires a controlled operation.
16. **PRODUCT-OWNER APPROVED — Historical data:** Preserve IDs, values, duplicates and analytics behavior; no fabricated historical events or automatic backfill.
17. **PRODUCT-OWNER APPROVED — Mortality source ownership:** Link new daily mortality records to immutable revisions and applicable ledger events; commit related writes in one Unit-of-Work transaction; never count the compatibility projection and linked event twice.
18. **PRODUCT-OWNER APPROVED — Discrepancies:** Show observed-versus-calculated difference, preserve both values/provenance, and make no automatic adjustment.
19. **PRODUCT-OWNER APPROVED — Analytics coexistence:** Preserve legacy analytics initially; label legacy-basis or incomplete coverage clearly.
20. **PRODUCT-OWNER APPROVED — Analytics cutover:** Require historical preservation evidence, parity tests, independent calculations, qualified review and product-owner acceptance.
21. **PRODUCT-OWNER APPROVED — Deletion/retention:** Restrict deletion of consequential history; prefer archival/deactivation. Exact retention duration requires legal/privacy review.
22. **PRODUCT-OWNER APPROVED — User attribution:** Distinguish self-reported operator attribution from verified identity; preserve effective, observed and recorded times separately.
23. **PRODUCT-OWNER APPROVED — Audit history:** Preserve source references, revision chains, correction decisions, event links and calculation versions; make calculated balances traceable to accepted inputs.
24. **PRODUCT-OWNER APPROVED — Mortality contribution policy (2026-12-12):** Preserve every independent mortality report with source identity and immutable revision history. Never add reports solely because dates or quantities differ. Only explicitly accepted additive contributions enter the accepted daily aggregate and population ledger. Corroborating, overlapping or excluded reports must not silently increase mortality. Preserve explicit zero, never deduplicate by date/quantity, and never count both contribution events and the aggregate projection. Exact operational interpretation remains subject to qualified review.
25. **PRODUCT-OWNER APPROVED — Transfer corrections (2026-12-12):** A transfer may be cancelled by exact reversals of both original legs. A replacement is optional and, if approved or required, must include one complete matching header and exactly two valid matching legs. Reversals and replacements are atomic; no one-sided correction affects population. Reversal-of-reversal is prohibited.
26. **PRODUCT-OWNER APPROVED — Opening-basis evidence (2026-12-12):** Existing-flock bases require typed evidence: observed counts retain method/time/limitations, documented bases retain exact source evidence, and legacy-derived bases retain source IDs/evidence or a reproducible manifest, calculation version and limitations. Legacy-derived values are not physical counts. A new flock's zero basis is separate from first placement. Exact case sufficiency remains professionally reviewed.
27. **PRODUCT-OWNER APPROVED — Historical duplicates and canonical selection (2026-12-12):** Preserve all historical duplicates. Never automatically select a canonical row by ID, ordering, date or quantity. Require explicit documented selection for a managed workflow; otherwise leave the date unmanaged. Do not merge, delete or backfill. Do not add global uniqueness to `daily_records`.
28. **PRODUCT-OWNER APPROVED — Managed mortality projection edits (2026-12-12):** Ordinary direct edits to a ledger-managed mortality value are prohibited. Managed changes use auditable revisions/corrections, preserve history and derive the compatibility projection from the accepted aggregate. Legacy workflows remain unchanged until cutover. Mortality stays non-null. Privileged repair tooling remains subject to engineering/security review.

### Pending qualified poultry-domain/veterinary validation

These are professional validation gates, not product-owner approvals: operational mortality-period and culling definitions; direct/estimated live-count methods; interpretation/escalation of discrepancies; species/production-specific population categories and advanced dimensions; and production formulas/thresholds. Qualified review is required before relevant calculations or recommendations are enabled.

### Pending engineering acceptance and feature gates

These are technical acceptance gates, not product-owner approvals:

- SQLite constraints, composite FKs and trigger behavior, including revision/current-projection integrity.
- `INSERT OR REPLACE` and recursive-trigger safeguards on all relevant connections.
- Atomic transfer posting, paired correction/reversal behavior, and Unit-of-Work transaction rollback.
- Chronological non-negative balance validation and order-independent results; exact same-boundary netting/precedence must be validated before calculation implementation.
- Migration rollback and populated-database preservation, including backup/restore and integrity verification.
- Effective-dated timezone representation, UTC precision/serialization, reporting-period storage and immutable calculation/audit trace implementation.
- Scoped canonical-row enforcement and contribution-level provenance/aggregation that preserves historical duplicates and includes every legitimate contribution exactly once.
- Cross-farm transfers remain disabled pending authentication, authorization and counterparty controls; secure correction approvals remain disabled pending a trusted identity boundary.
- Analytics cutover requires the approved preservation/parity/independent-calculation evidence, qualified review and product-owner acceptance; approval of the criteria is not approval to cut over.

### Future nullable migration — blocked

- Keep missing/unavailable workflows disabled until all consumers are status-aware, the exact SQLite rebuild is proven against populated databases and dependent FKs/schema objects, historical IDs/values and analytics are preserved, and the cutover evidence is accepted.
- The nullable migration remains separately reviewed and versioned. No migration implementation or enablement is authorized by these product decisions.

### Safe-to-defer features

Cloud/multi-user authentication, sensors, barcode/QR, external integrations, advanced cohorts, materialized balance caches and permanent retention schedules remain in later roadmap stages. Deferral does not remove any of the approved 16 product capabilities or the three development horizons.

## 10. Repository references reviewed

- [H1_1_POPULATION_DOMAIN_DESIGN.md](H1_1_POPULATION_DOMAIN_DESIGN.md) — proposed domain design, marked **PROPOSED — REQUIRES REVIEW**; product-owner Decisions 1–23 are approved as of 2026-12-11 and Decisions 24–28 are approved as of 2026-12-12, while specialist and engineering validations remain pending.
- [PRODUCT_ARCHITECTURE.md](PRODUCT_ARCHITECTURE.md) — dataclass/repository/UoW architecture and population-ledger principles.
- [ENGINEERING_STANDARDS.md](ENGINEERING_STANDARDS.md) — SQLite migration, provenance, null-versus-zero and correction requirements.
- [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md) — H1.1 acceptance, preservation and test expectations.
- [app/database/connection.py](app/database/connection.py) — baseline schema and cascade relationships.
- [app/database/models.py](app/database/models.py) and [app/database/__init__.py](app/database/__init__.py) — approved domain models and package exports.
- [app/database/repositories.py](app/database/repositories.py) and [app/database/unit_of_work.py](app/database/unit_of_work.py) — current persistence and transaction ownership.
- [app/database/migrations/runner.py](app/database/migrations/runner.py) and [scripts/migrate_database.py](scripts/migrate_database.py) — registry, transaction rules, backup and apply flow.
- [app/database/migrations/versions/add_measurement_observations.py](app/database/migrations/versions/add_measurement_observations.py) and [app/database/migrations/versions/add_correction_quality_review.py](app/database/migrations/versions/add_correction_quality_review.py) — schema/referential/append-only patterns.
- [tests/unit/test_migrations.py](tests/unit/test_migrations.py), [tests/unit/test_migration_cli.py](tests/unit/test_migration_cli.py), and [tests/unit/test_unit_of_work.py](tests/unit/test_unit_of_work.py) — migration preservation, backup, rollback and transaction test conventions.
- [app/services/farm_service.py](app/services/farm_service.py), [app/services/analytics_service.py](app/services/analytics_service.py), [app/frontend/main.py](app/frontend/main.py), and [app/services/measurement_observation_service.py](app/services/measurement_observation_service.py) — current mortality write, calculation, presentation and separate measurement-observation paths.

## 11. Audit boundary

This deliverable remains a read-only audit and plan. Product-owner Decisions 1–28 are recorded as approved on their stated dates, but no schema, code, migration, test, analytics, UI or historical data change is authorized. The pre-existing worktree changes are to be preserved. Implementation must wait for the applicable specialist and engineering acceptance gates, and the nullable migration remains blocked until its populated-database rebuild proof is accepted.

## 12. H1.1.5.2 — Population schema remediation design

**Status: PROPOSED — REQUIRES REVIEW; no schema or migration is authorized.** This section translates the H1.1.5.1 rejection findings into a proposed persistence and application design. Read it with [H1_1_POPULATION_DOMAIN_DESIGN.md](H1_1_POPULATION_DOMAIN_DESIGN.md), §14, which defines event and contribution semantics. Product-owner Decisions 1–23 remain approved as of 2026-12-11 and Decisions 24–28 are approved as of 2026-12-12. This section does not approve broader specialist or engineering validation.

### 12.1 H1.1.5.1 finding-to-remediation register

| Review finding | Proposed resolution | Main persistence/application impact |
|---|---|---|
| Multiple legitimate mortality contributions and their independent revisions/provenance are not representable. | Add `daily_mortality_contributions`, append-only `daily_mortality_contribution_revisions/current`, `daily_mortality_aggregate_revisions/memberships`, and one optional population-event link per accepted positive contribution revision. The aggregate daily row remains a projection, never a second ledger input. | New relational contribution/revision tables and event FK/unique key; repository command builds and validates the aggregate and manifest. Decision 24 approves provenance and no silent deduplication; exact additive/corroborating interpretation remains professionally reviewed. |
| Correction decisions do not reliably authorize only exact replacement effects; a correction can fail to reverse an old linked mortality event. | Store expected target/head and target snapshot/hash; add target-bound effect rows and a correction completion marker; validate exact old/new source revisions and linked event effects. Ignore unposted correction effects in balances. | New effect/marker tables or equivalent strongly typed relation, partial uniqueness for accepted successors, correction application service in one UoW transaction. |
| Paired transfer corrections are not complete or atomic in the schema. | Correction target is the transfer header and both original leg IDs. Require both exact reversals; if a replacement is approved, require its own matched header, legs and posting. Mark correction complete only after the full effect manifest validates. | `population_correction_effects` and `population_correction_completion_markers` relations; one UoW command; exact failure-injection tests. Decision 25 approves paired cancellation and optional replacement. |
| Reversal reason is required by the domain model but not by the event CHECK. | Add a non-empty reason check for `event_kind='reversal'`; enforce exact target, same flock, same effective bucket and positive quantity equal to target. | CHECK plus target-specific trigger; unit tests aligned with `PopulationEvent` validation. Reversal-of-reversal stays prohibited. |
| Opening bases can omit evidence/source rows. | Use `population_opening_basis_sources` plus typed internal evidence FKs and explicit external evidence references/snapshots. Enforce evidence shape by basis type; legacy-derived requires calculation version, exact input manifest, evidence and limitations. | Typed evidence relation or source-specific child tables; basis insert validator and application approval/evidence workflow. Decision 26 approves the categories and prohibits treating legacy-derived values as verified physical counts. |
| Timezone history permits unvalidated IANA text and later retroactive inserts. | Validate IANA zone at the application boundary; allow only controlled, explicit, non-retroactive effective-time changes in the normal path. Persist the exact timezone setting and UTC period bounds used. Historical corrections require separate preserved review rather than rewriting the timeline. | Database trigger prevents ordinary backdated settings; application uses `zoneinfo`, handles DST and records effective/recorded times; never infer past zones. |
| `daily_records.mortality` projection is checked but not owned/synchronized by the persistence path. | One UoW command owns revision, current aggregate, compatibility projection and applicable events. Add consistency guard for managed rows and a pre-commit verification of pointer, aggregate, membership, projection and event links. | No nullability change. Keep the compatibility value non-null and default unchanged; leave unregistered legacy rows on existing behavior. |
| Canonical daily row for a managed flock/date is not enforced without changing legacy duplicate behavior. | Add a scoped `ledger_daily_record_keys` registry, unique on flock plus farm-local reporting date, linking to the selected daily row and timezone setting. | FK/trigger validates row flock/date. Do not put a global uniqueness constraint on `daily_records`; Decision 27 forbids automatic selection/backfill and requires documented selection or no managed workflow. |

### 12.2 Proposed logical additions and changes

The existing eleven table names are not, by themselves, sufficient for all approved behavior. The following are logical proposals only; names/types/constraints require schema review before migration:

1. **`ledger_daily_record_keys`** — scoped canonical mapping from `(flock_id, reporting_date)` to one exact `daily_record_id` and timezone-setting ID. Use a composite FK to the existing daily-row/flock key and a trigger verifying the stored row date and flock. Do not alter legacy duplicates or create registry rows by historical backfill.
2. **`daily_mortality_contributions`** — immutable source identity tied to one canonical daily row, with source namespace/reference, source/client idempotency identity and creation attribution. Same date/quantity is not a deduplication key.
3. **`daily_mortality_contribution_revisions`** — append-only per-contribution revision number, predecessor, reported whole-bird quantity (zero allowed), source reference, actor attribution, `recorded_at`, and correction lineage. Unique contribution/revision number and unique predecessor prevent forks; exact contribution source is retained on every revision.
4. **`daily_mortality_contribution_current`** — one mutable accepted-head pointer per contribution, advanceable only to the exact approved successor. Pending/rejected requests do not move the pointer.
5. **`daily_mortality_aggregate_revisions` and `daily_mortality_aggregate_memberships`** — retain an immutable daily aggregate revision with its computed total, reporting date, timezone-setting ID, UTC bounds, aggregation-policy version and payload/manifest hash. This entity is the persistence mapping of the existing `DailyRecordMortalityRevision` domain contract; no separate `daily_record_mortality_revisions` table is proposed. The membership table links that aggregate revision to exact contribution revisions/dispositions. Enforce unique membership pairs and validate total under the approved aggregation policy. `daily_record_mortality_current.revision_id` references `daily_mortality_aggregate_revisions.revision_id`, with a composite `(daily_record_id, revision_id)` relationship requiring the selected revision to belong to the same daily record. `daily_records.mortality` remains that aggregate's non-null compatibility projection.
6. **Contribution event linkage** — extend the logical mortality source link so `population_events` references the exact `daily_mortality_contribution_revision_id` and aggregate snapshot. Add a partial unique constraint so an accepted contribution revision cannot create multiple original mortality events. A zero contribution creates no population event. Population calculations read linked contribution events only, not the daily aggregate and its component contributions together.
7. **`population_correction_effects` and `population_correction_completion_markers`** — add a typed effect relation binding a decision to its exact event, contribution revision or transfer target and every required reversal/replacement result. Add a completion/posting marker per correction set. Only completed, validated effect sets may affect population. For mortality contribution corrections, require the exact old event reversal if one exists, the successor revision, and a replacement event only when its new quantity is positive.
8. **Transfer correction completion** — use `population_correction_effects`/`population_correction_completion_markers` with one exact transfer header, both exact original leg IDs and one approved decision. Require exact out/in reversals with matching original legs. If replacement is approved, require new header plus exact pair and posting. Incomplete correction legs remain inert, and originals remain active until completion.
9. **`population_opening_basis_sources`** — replace or constrain generic polymorphic evidence with typed FKs for internal observations/daily rows and explicit external document evidence with captured snapshot/hash and recorded attribution. A basis-type validator requires the appropriate evidence manifest; source IDs alone cannot claim the content was reviewed.
10. **Timezone history controls** — validate zone names with IANA `zoneinfo` before insert; add a database guard against ordinary retroactive effective dates. Persist source timezone-setting ID, farm-local date and already-converted UTC boundaries on each period assertion. Timezone changes do not recalculate existing boundaries.

### 12.2.1 Canonical proposed logical entity inventory

The following names reconcile the mortality and correction proposals in both H1.1 documents:

| Logical entity | Canonical proposed physical name |
|---|---|
| Existing daily mortality aggregate current pointer | `daily_record_mortality_current` |
| Daily mortality contribution identity | `daily_mortality_contributions` |
| Daily mortality contribution revisions | `daily_mortality_contribution_revisions` |
| Daily mortality contribution current pointer | `daily_mortality_contribution_current` |
| Aggregate mortality revisions | `daily_mortality_aggregate_revisions` |
| Aggregate membership/disposition | `daily_mortality_aggregate_memberships` |
| Scoped canonical daily-record registry | `ledger_daily_record_keys` |
| Correction exact effects | `population_correction_effects` |
| Correction completion marker | `population_correction_completion_markers` |
| Opening-basis evidence | `population_opening_basis_sources` |

No actual schema or migration is created by this inventory. Existing table names in migration `0003` remain the implementation being reviewed until a separately authorized remediation migration or pre-release revision is accepted. The existing `DailyRecordMortalityRevision` domain contract maps to `daily_mortality_aggregate_revisions`; no physical `daily_record_mortality_revisions` table is proposed for the aggregate history.

The aggregation policy is not assumed to be “sum every source row.” Decision 24 requires explicit acceptance for additive contributions and prohibits silently adding corroborating, overlapping or excluded reports. Qualified review must still establish the operational interpretation for source-specific or overlapping reports; until resolved, the corresponding aggregate revision and ledger effects are blocked. A whole aggregate reported by one source is one contribution and is not decomposed into guessed birds or events. The approved period-end eligibility remains; no exact death time or same-effective-time precedence is introduced.

### 12.3 Correction, transfer and transaction contract

The repository/UoW operation uses the existing shared connection and `BEGIN IMMEDIATE` pattern. It rechecks the expected target head after obtaining the write reservation, so two requests against the same source revision cannot both append accepted successors. A unique accepted-successor constraint and one terminal decision per request provide a database backstop. Stale competing requests must be explicitly invalidated/rejected or returned for review; they never retarget silently.

For any correction, persist the exact request target and immutable before-state snapshot/hash. A decision is bound to that request; effect rows reference the same decision and target. SQLite FKs/checks/triggers enforce exact identifiers, same-record revision chains, one reversal per target, positive quantities and row-level flock/time/quantity consistency. A replacement must identify the exact target and cannot be associated solely by carrying a decision ID. Rejected/pending decisions cannot authorize effects.

For event corrections, reverse the exact target once and add a replacement only under its approved request, matching target scope/effective bucket and authorized payload. For contribution corrections, reverse the exact old contribution event if linked, append the successor contribution revision, rebuild the aggregate manifest/projection, and link at most one replacement event to that successor if positive. If no prior event exists (non-enrolled or pre-activation), append source history/projection only; do not backfill.

For transfer corrections, one transaction contains decision, both exact reversal legs, optional complete replacement transfer, and correction completion marker. Triggers validate both endpoints, quantities, effective times and decision identity. A failure at either leg rolls back the full operation. A committed but incomplete effect set has no completion marker and changes no calculated balance. Do not count the original as neutralized until both reversals have passed the completion guard.

The database cannot prove verified actor identity, independently enforce the trusted reviewer role before authentication exists, or guarantee a sequence of unrelated statements becomes atomic if callers use separate connections. The service must not expose correction/transfer write APIs before the UoW operation exists; all related writes use the same connection and transaction. Actor attribution remains self-reported/system/imported, not identity verification.

### 12.4 Projection ownership and canonical-row coexistence

For a managed daily row, the source of truth is the accepted contribution revision set plus its aggregate revision/manifest. The current daily-record row and `daily_records.mortality` are compatibility projections. No legacy analytics query is changed in this stage.

Proposed transaction order:

1. `BEGIN IMMEDIATE`; validate enrollment, explicit farm timezone, local date, activation boundary and canonical-row mapping.
2. Insert/retrieve the exact canonical daily row through the scoped key registry; retain all unregistered historical duplicates untouched.
3. Append contribution identity/revision(s), check idempotency, and validate source dispositions under the approved policy.
4. Append aggregate revision and membership manifest; update accepted contribution heads and aggregate current pointer.
5. Set the non-null `daily_records.mortality` compatibility value to the aggregate; do not permit it to become NULL or infer explicit zero from its default.
6. Append accepted contribution event(s) only when eligible; if correcting an existing linked contribution, append its exact reversal/replacement set.
7. Verify totals, current pointers, row ownership, source/event uniqueness, correction completion and FKs; commit only if all checks pass.

Any error before commit rolls back records, pointers, projection and events together. A managed-row guard rejects a projection value that disagrees with its accepted aggregate; an explicit pre-commit repository assertion covers cross-table aggregate sums that SQLite CHECK constraints cannot express. Unmanaged legacy rows retain current behavior. A duplicate date in old data is never merged or selected by row ordering; the managed workflow must make an explicit, reviewed canonical-row choice or leave that date unmanaged.

### 12.5 Migration `0003` disposition

Migration `0003` is now the sole consolidated pre-release population migration. Its definition and checksum are immutable once it is first applied or recorded in a shared migration ledger.

The canonical mortality contribution, revision, aggregate, pointer, canonical-row, correction-effect and projection entities are created together in migration `0003`.

No historical events, contributions, opening bases or memberships are created by migration 0003. Existing 0001 and 0002 migrations remain unchanged.

If an unknown database is later discovered and already records population migration history, stop and reconcile it explicitly. Do not infer deployment status from local Git untracked state or automatically adopt or checksum-bypass existing objects.

### 12.6 Product decisions, specialist review and engineering acceptance

**No further product-owner policy is inferred from the approvals already recorded.** The exact professional meaning of additive/corroborating/overlapping mortality reports remains open, as does exact count-method sufficiency and evidence sufficiency where specialist review is required. Privileged maintenance/repair tooling remains an engineering/security question. The exact replacement payload scope is constrained by Decision 25 but still needs implementation review.

**Qualified poultry-domain/veterinary review remains pending:** operational mortality-period and culling definitions; source contribution meaning and additive eligibility where it affects production data; direct/estimated count methods; discrepancy interpretation/escalation; species/production-specific population categories; and formulas/thresholds. No professional approval is claimed.

**Engineering acceptance remains pending:** final schema/ERD and migration version; SQLite composite-FK/partial-index/trigger semantics; exact target and correction-marker constraints; paired transfer correction rollback; projection consistency and canonical-key concurrency; IANA/tzdb/DST boundary tests; contribution idempotency and audit queries; exhaustive `INSERT OR REPLACE` tests for every immutable identity under both recursive-trigger settings; migration checksum/rollback/fresh-populated preservation; and repository/UoW concurrency tests. Chronological population calculation and same-effective-time precedence remain blocked. Nullable mortality, all-consumer cutover and analytics cutover remain separate later gates.

### 12.7 Required remediation test plan

Before acceptance, add tests (not in this design task) for:

- Several distinct contributions on one canonical flock/local date, including equal quantities with distinct source identities; retries and conflicting idempotency payloads; historical duplicate rows untouched.
- Contribution revision append, correction, rejection, competing stale requests, aggregate membership manifests, aggregate calculation/version/hash and trace from projection through event to every included contribution revision.
- Exactly-once event linkage per contribution revision; zero has no event; event reads never also count aggregate/projection; no automatic split of a single aggregate assertion.
- Exact event-target replacement rejection when flock, event, quantity, effective bucket, decision or request target differs; existing linked event must be reversed before replacement becomes active; pending/rejected decisions remain inert.
- Transfer correction exact original out/in targets, both reversals, optional approved replacement pair, endpoint/quantity/effective-time mismatches, and injected failure after every write. Incomplete corrections have no completion marker and leave both original legs active.
- Reversal requires a non-empty reason, exact target, same flock and effective bucket, equal positive quantity, one reversal maximum, and no reversal-of-reversal.
- Each opening basis type’s required evidence and immutable source manifest; legacy-derived version/input snapshot/limitations; invalid or missing evidence rejected.
- Valid/invalid IANA names, attempted retroactive timezone insert, controlled timezone change, unchanged historical UTC bounds, DST-short/long days, and ambiguous/nonexistent wall-time handling.
- Managed-only canonical key uniqueness under concurrent writers, invalid flock/date mapping rejection, no global uniqueness on legacy rows, and explicit handling when duplicates pre-exist.
- Unit-of-Work write order, projection/head/aggregate consistency, transaction rollback at each step, successful retry, FK/integrity checks and migration rollback.
- Fresh and populated disposable database rehearsal of consolidated migration `0003`, with preserved historical rows and no fabricated contribution or opening backfill.

This section is a remediation design only. It does not declare H1.1.5 accepted, does not mark product or professional questions approved, and does not declare the population ledger active or production-ready.
