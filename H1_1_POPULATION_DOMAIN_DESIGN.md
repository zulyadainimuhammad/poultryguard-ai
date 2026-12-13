# H1.1 Population Domain Design

**Status:** PROPOSED — REQUIRES REVIEW<br>
**Scope:** H1.1 production-data foundations and population history<br>
**Type:** Documentation-only logical/domain design; not implemented
**Baseline context:** Repository branch `feat/h1-1-production-data-foundation`; current working tree was clean when this design was prepared.

## 1. Purpose and design boundaries

Define an implementation-ready population domain for poultry flocks that can explain a balance over time, preserve source history, distinguish events from observations, and coexist safely with current daily records. Product-owner Decisions 1–23 were approved on 2026-12-11, and Decisions 24–28 were approved on 2026-12-12. The overall design remains **PROPOSED — REQUIRES REVIEW**; specialist validation, engineering acceptance and migration approval are pending. This document does not implement schemas or alter current behavior.

The design follows the approved architecture:

- The population movement ledger, rather than a mutable `current_count`, explains calculated population.
- Event quantities are positive integers; event kind or explicit direction determines whether a movement adds to or subtracts from a flock.
- An observed count is a separate observation and never overwrites a calculated balance.
- Consequential history is append-only; corrections and reversals preserve originals.
- Related reads and writes use the existing Unit of Work boundary and explicit versioned migration approach.
- Existing daily-record workflows and analytics remain as-is until separately reviewed and proven ready to cut over.

Product-owner Decisions 1–23 were approved on 2026-12-11, and Decisions 24–28 were approved on 2026-12-12. They are recorded in §9.2. These approvals do not approve the domain design as a whole, establish technical acceptance, or claim qualified poultry-domain/veterinary review. This design covers whole-bird population counts; specialist validation remains required for production-specific definitions, methods, interpretation, formulas and thresholds. It does not set legal retention periods or a universal method for estimating a flock count.

## 2. Population concepts and vocabulary

### 2.1 Event versus observation

An **event** asserts that birds entered or left a flock, or that a justified population adjustment was posted. An **observation** asserts that someone counted or otherwise observed a number of live birds at a particular time. They are different facts:

- Events contribute to the calculated population balance.
- A direct live-bird count does not contribute to that balance.
- A reconciliation adjustment is a separate, reasoned event that can change the calculated balance after review; merely entering an observed count cannot.

All event and count quantities are non-negative whole numbers. For movement events, quantity must be strictly positive. A zero is not a movement and must not be used to mean “not recorded.” A directly observed count may legitimately be zero, for example after a flock has been fully removed. Missing/unavailable counts remain absent and are not represented as zero.

### 2.2 Event vocabulary

Every posted event has an immutable identifier, flock association, event kind, positive whole-bird quantity, effective time, recording time, source/provenance, and a traceable actor/source attribution. A reason is required for corrective, adjustment, and other-removal events; the product should require an explanatory reason for ordinary events where appropriate. Additional event-specific attributes are described below.

| Kind | Meaning and population effect | Required event-specific attributes and validation |
|---|---|---|
| **Initial placement** | First documented introduction of a cohort into a newly tracked flock. Adds its quantity. It is an event, not a second copy of the flock's opening balance. | Positive quantity; effective date/time; source/supplier or batch reference when known; flock and placement context. A flock's first placement is allowed once for the designated start of a new ledger. Additional birds later are additional placement events, not edits to the first event. |
| **Transfer in** | Birds enter a destination flock from another flock. Adds quantity to the destination. | Positive quantity; transfer business-event ID; source flock and source-farm identity/reference; effective time; source/destination legs must match in quantity and be posted atomically. The source must be a distinct flock. |
| **Transfer out** | Birds leave a source flock for another flock. Subtracts quantity from the source. It is the paired source leg of a transfer, not an independent transfer business event. | Positive quantity; the same transfer business-event ID and destination reference as the corresponding transfer-in leg; effective time; quantity must match destination leg. |
| **Mortality** | Birds found dead during a stated period or at a stated event time. Subtracts quantity. It records a death count, not a clinical cause or diagnosis. | Positive quantity; effective date/time or defined reporting period; source and recorder; optionally cause/notes as non-authoritative metadata. Do not combine intentional culls with mortality. |
| **Culling** | Birds deliberately selected and removed from the live population under a farm decision or defined management process. Subtracts quantity. | Positive quantity; effective time; reason/category as selected from a product-approved vocabulary or documented free-text reason; source/recorder. Do not imply veterinary recommendation or a universal culling rule. |
| **Sale** | Birds sold and removed from the flock. Subtracts quantity. A commercial sale/dispatch record, if introduced, is a related domain record rather than a substitute for the population movement. | Positive quantity; effective time; buyer/order/dispatch reference when available; flock and source. If commercial and population records are both posted, the use case must commit or roll back both together. |
| **Other removal** | A known removal not represented by mortality, culling, sale, or transfer, such as a documented disposal or movement outside the tracked flock boundary. Subtracts quantity. | Positive quantity; required reason/category and explanatory reason; effective time; destination/disposition/source reference when known. Must not be used as an unexplained balancing bucket. |
| **Direct live-bird observation** | A count of birds judged alive in the flock at an observed time. It does not alter calculated population. | Whole-number count including zero; observed time, recorded time, method/protocol and source/recorder; optional coverage/limitations and evidence reference. Missing count is not zero. Any estimated count must be explicitly labelled estimated and use a reviewed method. |
| **Reconciliation adjustment** | A reviewed, explicit correction to the ledger balance when a documented discrepancy is accepted as a population change not otherwise represented. It adds or removes the stated quantity according to an explicit `increase`/`decrease` direction. It does not convert an observed count into an event automatically. | Positive whole-number quantity; required direction; required reason; link to the discrepancy/count and review decision; effective time; recorder/reviewer attribution where available. A decrease cannot make the running balance negative. An adjustment is not classified as mortality, culling, or a known sale. |
| **Correction / reversal** | A separately recorded operation on a previously posted event. A reversal neutralizes that event's population effect. A correction is represented by reversal plus a new, corrected event (or corrected transfer pair), atomically. | Exact target event/transfer; required correction reason; request and decision history; unique reversal relationship; replacement link when applicable. Never edit or delete the original event. |

The vocabulary is intentionally small. Hatching/recruitment, category/sex-specific counts, multiple species in a flock, escapes, predation, and detailed disposal categories require product/domain review before adding event kinds or dimensions.

### 2.3 Quantity and direction rules

Persist quantity as a positive whole-bird count for movements, with movement kind defining its normal effect. For reconciliation adjustments, require a separate direction field. Never encode a removal as a negative quantity, infer direction from a sign, or overload an event type with an ambiguous sign convention.

For a reversal, retain the original positive quantity and derive the exact inverse effect from the target event. The reversal record must not accept an unrelated quantity or direction that can partially or incorrectly neutralize the target. A partial correction should be expressed as a full reversal of the erroneous event and a replacement event for the corrected quantity, not as mutation of the old quantity.

## 3. Population calculation and observation reconciliation

### 3.1 Balance definition

For flock `F` at time `T`, the conceptual balance is:

```text
calculated population(F, T)
  = opening population(F)
  + placements effective by T
  + transfers in effective by T
  + adjustment increases effective by T
  - transfers out effective by T
  - mortality effective by T
  - culling effective by T
  - sales effective by T
  - other removals effective by T
  - adjustment decreases effective by T
  + effects of accepted reversal/replacement history effective by T
```

In implementation, accepted event effects are evaluated in effective-time order. Events for the same flock with the same effective timestamp form one balance bucket; event/transfer IDs may provide stable display order, but must not determine arithmetic order. Apply the bucket as a batch under the simultaneous-event contract in §3.6. Resolve the accepted correction graph before calculating a bucket: a superseded original remains in audit/as-recorded history but is not counted again as a separate active movement alongside its accepted replacement. Pending correction requests do not change the balance.

The running balance must not be negative at any point in the accepted sequence of time buckets, not merely non-negative at the latest date. Backdated entries within the active ledger period require a full chronological revalidation of the affected and subsequent buckets in the same transaction. An event earlier than the ledger's opening effective time is not ordinary backdating; it requires an explicitly reviewed baseline/history operation.

### 3.2 Opening population and placements

Opening population is the count immediately before the ledger's effective start. It is not automatically `flocks.initial_count` and must have an explicit basis and effective time.

- **Newly tracked flock:** Start from opening population zero immediately before the first actual bird introduction. Record that introduction as a separate initial-placement event. Do not also initialize the opening population to the placement quantity. The zero opening basis and placement have separate identifiers and provenance.
- **Existing flock entering the new ledger:** At its activation boundary, establish a documented opening basis. Supported basis types are `observed_count`, `documented_record`, and `legacy_derived`, subject to applicable evidence and approval requirements. This is a new starting point, not a fabricated historical placement or a silent import of prior movement history. A legacy-derived opening basis is a calculated compatibility basis using declared legacy source rows and a calculation version; it is not a verified physical count and does not reconstruct historical movements. Retain its source records, calculation version, known missingness, and limitations. Historical daily records are not automatically converted into population events.
- **Post-opening additions:** Record as later placements (or approved transfer-ins) and include only once. Never increase both opening population and placement by the same quantity.

Opening basis is applied immediately before events at the activation effective time; events at that timestamp are then evaluated under the approved simultaneous-event invariants. The activation record must include activation effective time, basis type, calculation version where calculated, source-record identifiers, supporting evidence, known gaps/limitations, recording time and actor/source attribution. Product Decision 1 approves the opening-balance semantics and supported basis types; case-specific evidence sufficiency and controls must be captured for each basis. Product Decision 5 requires an explicit activation boundary and prohibits historical reconstruction; it does not approve a universal boundary-selection or mid-period activation procedure. Those procedures remain gated pending relevant technical and qualified domain review.

**Ledger activation boundary rule (implementation procedure pending review):** Each enrolled flock has an explicit activation boundary. The opening balance is the population immediately before post-activation events. The boundary-selection procedure, including any treatment of a boundary falling inside a reporting period, requires review before activation behavior is implemented. Completed legacy mortality periods ending at or before activation may be used as evidence in a specifically labelled legacy-derived opening calculation, with their exact daily-record IDs and calculation version, but must not also be imported as ledger events or deducted again after opening. Periods before activation remain historical source data, not backfilled movements.

If activation is requested inside a reporting period, do not apply that period's whole daily mortality aggregate to the opening balance or ledger: it can include deaths before activation, and its intraperiod timing is unknown. Any partial-period activation/reconciliation process requires separate technical and qualified poultry-domain review and must establish an opening basis at the activation instant without fabricating a mortality split. Count post-activation mortality only from separately documented evidence for the subperiod `[activation, period_end)` if that process is later accepted; otherwise leave that period unresolved/outside the ledger. Never deduct pre-activation mortality from the new opening population.

### 3.3 Calculated versus observed

Expose and label separately:

1. opening population and its basis;
2. calculated population at the requested time and the accepted events used;
3. directly observed live-bird count, with method and observation time;
4. discrepancy, defined as `observed count - calculated population`, only when both values exist and their comparison times/periods are meaningful;
5. data coverage and unresolved movements, corrections or reviews.

Never copy an observed count into the calculated balance, change the opening balance to match it, or silently substitute one for the other. If observation and calculated population refer to different instants, show the temporal mismatch and avoid presenting the arithmetic difference as a contemporaneous discrepancy.

### 3.4 Recording and investigating a difference

When a comparable observation differs from the calculated balance:

1. Preserve both source values, their times, method, and provenance.
2. Create or update a discrepancy/reconciliation case linking the count and calculated-ledger snapshot (including calculation version/input event IDs).
3. Record investigation notes/evidence and the disposition: unresolved, explained without a ledger change, or adjustment proposed/approved/rejected.
4. If a change is approved, post a distinct reconciliation adjustment with direction, positive quantity, reason, target discrepancy, decision, and actor attribution where available.
5. Recalculate and retain the before/after trace. Do not change the original count, original movements, or prior calculated result.

An unexplained difference is allowed to remain unresolved and visible. It is not permission to invent a loss event or force balances to match.

### 3.5 Effective-time and as-recorded reporting

These are separate reporting views and must be named and labelled:

- **Effective-time report:** the currently accepted reconstruction of population at historical business time `T`, using accepted facts known through recording-time cutoff `R` (default `R` is the report's issue cutoff). It includes an event only when its effective instant (or explicitly modelled effective reporting period) falls on or before `T`. A correction approved later can therefore change a newly generated reconstruction of an earlier effective time.
- **As-recorded report:** what the system had recorded and accepted by recording-time cutoff `R` for business time `T`. Include only source events, opening bases and terminal decisions whose immutable `recorded_at` is at or before `R`; a correction approved after `R` is excluded, even if its effective time is earlier. Requests pending at `R` remain pending and do not change the balance.

Later approval must not silently rewrite an already issued report. Preserve each issued result as an immutable report snapshot (or equivalent immutable output plus manifest), including report ID, view type, business-time cutoff `T`, recording-time/knowledge cutoff `R` for every view, generated/issued time, calculation version, timezone/reporting period, opening-basis ID, source event, transfer and daily-mortality revision IDs, correction/decision IDs, effective timestamps and recording timestamps. Preserve the rendered result or deterministic result payload and a content hash so the original can be retrieved and checked. A newly generated effective-time report may show the corrected reconstruction; an as-recorded report at an earlier `R` continues to show what was known then. If a corrected report is issued, create a new report linked to the prior one and identify the reason; never replace the earlier report in place.

Calculation version and source IDs make both views traceable; the timestamps determine which facts are eligible in each view. A report snapshot is not a substitute for the ledger and must not be used to post a population balance.

### 3.6 Date, time and simultaneous-event contract

**PRODUCT-OWNER APPROVED — Decision 2: Farm timezone (2026-12-11)**

- Every farm must have an explicitly configured IANA timezone before population-ledger activation. Do not infer it from the computer or server.
- Preserve timezone configuration history and effective dates. Reporting dates follow the farm's local calendar; convert reporting-period boundaries to UTC using the configured timezone and account for daylight-saving transitions where applicable.
- Do not retrospectively assign inferred timezones or timestamps to historical records. Existing farms do not have to activate the population ledger immediately.

**Approved time and simultaneous-event policies, with technical and specialist validation still pending:**

- Store effective instants and system `recorded_at` instants as timezone-aware UTC timestamps at a documented precision. Reject naive timestamps; normalize accepted instants to UTC without discarding the original source/timezone evidence where relevant. `recorded_at` is assigned by the trusted application/persistence boundary when the write is accepted and is immutable; it is not the user-entered effective time. Precision, serialization and trusted-clock details remain technical validation gates.
- Use the explicitly configured, effective-dated farm timezone to derive farm-local dates and convert reporting-period boundaries to UTC. The current farm model has no timezone field, so ledger activation must remain blocked until the required setting exists.
- Mortality reporting follows the farm-local reporting period, and a daily aggregate becomes eligible at that period's end. Never invent an exact death time. The exact operational interpretation of the reporting period remains subject to qualified poultry-domain review. Store the local date, timezone and UTC interval/source-period evidence; daylight-saving transitions can make a local day shorter or longer than 24 hours.
- `daily_records.record_date` is a date-only value, not a timezone-aware instant. For a new mortality revision, interpret it as the farm-local reporting date only when the farm's IANA timezone is configured; derive UTC bounds from the selected local reporting-period boundaries and preserve the date, timezone and derived bounds with the revision. Do not treat the date as midnight UTC or as the mortality event's exact time. Existing historical dates have no inferred timezone or instant; preserve them as recorded.
- Daily aggregate mortality has period precision, not an invented within-period event time. A reported aggregate becomes eligible at the end of its reporting period and contributes to the end-of-period balance. A point-in-time calculation strictly inside the period must disclose insufficient temporal precision and must not allocate the aggregate across the period or treat it as an exact-time event. Qualified poultry-domain review of period interpretation remains required before relevant calculations are enabled.
- At a period-end boundary, resolve the accepted correction/source-revision graph first; an aggregate contributes only if its revision is `reported` and its value is positive. Explicit zero has no movement effect; missing/unavailable remains disabled pending the separately reviewed nullable migration and status-aware consumer cutover.
- Results and validity must not depend on database ID, insertion order or arbitrary row ordering. The running balance must not become negative at any accepted chronological point. The exact same-boundary netting/precedence policy—including interaction of period mortality with exact-time movements and simultaneous inflows/outflows—remains a validation gate; do not encode a preferred policy in calculation behavior before it is reviewed.
- Every movement at an equal effective time must be evaluated under a deterministic policy, not sequentially by insertion order, event ID, transfer ID or recording time. Stable IDs may order audit display only. Any causal sequence must be explicitly represented and reviewed; otherwise the approved policy must still produce order-independent results and satisfy the non-negative running-balance invariant.
- A transfer header and its source/destination legs share one effective time and form one atomic transfer group. Related transfers and corrections are atomic. Exact same-boundary transfer netting/precedence remains subject to the same validation gate; a transfer-in cannot be selected as funding for a transfer-out merely by arbitrary ordering.
- Backdated events and approved corrections keep their business-effective time separate from their later recorded/decision time. Revalidate every affected bucket and all later balances before commit. If the correction would make any bucket invalid, do not approve/post it as-is; record a visible failure/invalidation or require reviewed corrected data.

Product-owner Decisions 2, 6 and 7 establish the timezone, period-end eligibility and order-independence/atomicity requirements. Qualified poultry-domain review is still required for the exact operational period interpretation and point-in-period or related production meaning. Engineering acceptance remains pending for UTC precision/serialization, configuration validation/storage, ambiguous/nonexistent explicit local-time handling, same-boundary netting/precedence, and immutable report snapshots. Do not silently shift an ambiguous or nonexistent explicit local time.

## 4. Transfers between flocks

### 4.1 Recommended representation: one business event, two movement legs

Represent a transfer as one immutable **transfer business event/header** with exactly two related population movement legs: one `transfer_out` for the source flock and one `transfer_in` for the destination flock. The header records the common transfer identifier, effective time, positive transferred quantity, source and destination, provenance and any counterpart/reference. Each leg references the same header and has the same positive quantity.

This combines a single business intent and deduplication identity with explicit, flock-local ledger effects. It avoids treating the transfer as two unrelated actions, and lets each flock's balance query explain its own movement. The two legs are not two transfers and must not be summed as a global count of birds moved.

### 4.2 Atomicity and validation

Create header and both legs inside one existing Unit of Work transaction. Validate source and destination identities, active eligibility, distinct flocks, matching quantity/time, and source running balance after considering effective-time order. Any failed validation, insert, or constraint must roll back all three records. Do not permit a transfer to be posted with only one leg.

A transfer may be partial: quantity is the actual number moved, and the untransferred source population remains. A multi-part operation is represented by separately identified, positive-quantity transfers (or a specifically approved batch workflow), each atomic and independently auditable. Never use a negative quantity or edit an earlier transfer to encode a later partial movement.

Prevent duplicates using a caller-supplied idempotency key unique within its documented scope, plus source references where available. Replaying a request with the same key and same normalized payload returns the existing result; reuse of a key with different payload fails explicitly. Do not rely only on matching flock/date/quantity, which could collapse legitimate repeated transfers.

### 4.3 Same-farm and cross-farm transfers

For same-farm transfers, both flock identities and both legs are within the same farm. For cross-farm transfers, preserve both farm identities and counterpart provenance, but keep posting disabled until authentication, authorization and counterparty controls exist. A free-text source/destination claim is not verified consent. Same-farm transfer functionality may be developed first; this approval does not establish a cross-farm acceptance workflow or enable cross-farm posting.

### 4.4 Corrections, duplicates and invalid balances

The approved correction lifecycle requires an exact target and reason; pending requests do not change population. Approval uses reversal/replacement, and a transfer correction atomically reverses both original legs and posts a valid replacement pair only if needed. Prevent one-sided reversal or duplicate replacement with uniqueness/invariant checks. Do not enable reversal-of-reversal behavior without separate review. Secure approval authority and role enforcement remain deferred until a trusted authentication/authorization boundary exists.

The source must have sufficient calculated population at the transfer's effective time; otherwise reject with an actionable error. Re-evaluate the affected source history when a transfer is backdated. Destination addition and source subtraction must commit together. Do not permit negative source balances, orphan legs, mismatched legs or double counting.

## 5. Legacy compatibility and staged adoption

### 5.1 Current behavior to preserve

The current application stores `daily_records.mortality` as a non-negative integer defaulting to zero. `FarmService.create_daily_record` checks cumulative mortality against `flocks.initial_count`; `AnalyticsService` calculates current size and mortality summaries from that initial count and daily mortality. Existing flocks and daily records therefore have established behavior that must not be changed by this design or by an unreviewed migration.

The current data model does not establish that a historical daily-record zero was a verified observation of zero deaths, nor does it provide complete movement history. Do not infer missing placements, transfers, removals, live counts, event times, reasons, actors, or correction provenance from the old rows. Do not backfill historical movement events automatically.

### 5.2 Coexistence strategy

Adopt in stages:

The approved duplicate-record policy preserves all historical duplicates and existing legacy behavior. New ledger-managed workflows use one canonical daily record per flock and farm-local reporting date; corrections append mortality revisions to that record. Preserve the provenance of each legitimate mortality contribution and ensure it is included in the ledger once. Never deduplicate based only on date or quantity. The technical representation of multiple contributions and their aggregate remains to be designed.

1. **Preserve current path:** Keep `daily_records`, its record semantics, existing analytics queries and displayed outputs unchanged initially. No historical movement backfill and no silent change of metric meaning.
2. **Declare ledger boundary:** For a flock enrolled in the new ledger, record an explicit opening basis and effective time. Identify whether the basis is an observed count, a documented opening record or a legacy-derived calculation. Keep source evidence and the limitations. No assumed universal baseline.
3. **Single-write/linked-write rule for new mortality:** A ledger-managed workflow maintains one canonical daily record per flock and farm-local reporting date. For that record, preserve the identity and provenance of each legitimate mortality contribution and ensure each is included exactly once; do not count both component contributions and their aggregate/revision/event. A positive accepted aggregate in the active ledger period maps to at most one linked ledger contribution for its exact source revision; do not split an aggregate into guessed individual events. The legacy analytics continue to read the daily record only; the ledger calculation reads its linked contribution only. The same death count appears in two compatibility surfaces, never twice in one ledger calculation. A positive source revision for a non-enrolled flock or before its ledger activation remains source history and is not automatically backfilled as a movement; it may be considered only as declared opening-basis evidence.
4. **Other new population events:** New placements, transfers, culls, sales, removals, observations and adjustments are recorded in the ledger domain. Do not reinterpret them inside legacy analytics. Any legacy screen/summary that cannot represent these effects must remain explicitly labelled as legacy-basis/incomplete for the ledger period, or be hidden from making a current-population claim pending an approved replacement view.
5. **Explicit source ownership:** Store/derive an unambiguous link and source-of-truth contract for legacy-linked mortality. The ledger query must include the event once and must never add both `daily_records.mortality` and its linked event. A missing link, conflicting values, or dual-write failure must fail visibly and roll back; do not silently pick one.
6. **No silent historical reconciliation:** Historical daily records remain unchanged and outside the movement ledger unless a separately approved, evidence-backed migration/reconciliation is designed. A user-reviewed opening basis is not a claim that prior movements have been reconstructed.

If future UI work enters a mortality event directly without creating/updating a daily record, existing analytics will not include it. Until analytics cutover, such records must be clearly disclosed as outside the legacy summary; preferably, the coexistence workflow should route applicable daily mortality entry through the linked write described above.

#### Legacy mortality row-to-event contract (proposed)

- For a new ledger-managed workflow, one canonical daily-record row exists per flock and farm-local reporting date; a second competing row for that managed date is not created. Preserve each legitimate mortality contribution's identity and provenance and ensure it affects the ledger exactly once. The contribution/aggregate storage contract must not count both components and the canonical aggregate/revision/event. Historical duplicate rows remain unchanged and outside automatic ledger conversion; do not merge or deduplicate them by date or quantity. Keep the existing legacy path unchanged until the new workflow is separately implemented and accepted.
- A daily record whose mortality is zero creates no population movement. Zero remains a recorded legacy value, not an event with quantity zero. A repeated processing attempt for that row is an idempotent no-op.
- The current schema uses a non-null `mortality` column with a default of zero and cannot represent “not reported” separately from zero. `DailyRecordMortalityRevision` is the authoritative source for reported mortality value and status; missing/unavailable revisions require a NULL reported value. Historical zero values are ambiguous and must not be reclassified. Do not encode missingness as a zero movement, a zero-valued revision, or an undocumented sentinel in the compatibility column.
- Assign each new mortality source value an immutable source-revision identifier. Use a unique idempotency identity for the daily-record ID plus source revision, and a database uniqueness rule that permits at most one original aggregate event for that revision. Same-key/same-payload retry returns the linked result; same-key/different-payload fails. Correction-created reversal/replacement records link to the same correction chain but do not become duplicate independent contributions. For a zero revision, no event is created.
- Daily mortality revisions and their correction requests/decisions may exist for enrolled and non-enrolled flocks. If the targeted revision has no linked population event, approval appends the corrected source revision and updates the compatibility projection transactionally, but creates no population-event reversal or replacement. This applies to non-enrolled flocks and pre-activation periods; correction must never backfill population history.
- If the targeted positive revision has a linked active-ledger mortality event, approval atomically reverses that event and creates a replacement event only when the corrected reported value is positive. Correcting a linked positive revision to zero or to an allowed missing/unavailable status reverses the old event and creates no replacement. Correcting a zero or missing/unavailable revision to a positive value creates an event only if the flock is enrolled and that reporting period is within its active ledger boundary; otherwise it appends source history only. Rejected/pending requests do not change the accepted balance or compatibility projection.
- Only an explicitly approved correction may update `daily_records.mortality` to the corrected current compatibility value. Preserve the prior assertion in the immutable revision chain and the request snapshot before updating; never silently overwrite it or permit an untracked ordinary edit. The approved correction, any applicable reversal/replacement, source-revision append, nullable compatibility-projection update, and decision must commit or roll back together.
- The daily-record write and linked event write must be in one Unit of Work transaction. Any validation, constraint, or write failure rolls both sides back. Enforce exact flock/source linkage, positive whole-bird event quantity, one source event per revision, and idempotency in both service validation and database constraints. A discrepancy between the stored legacy value and its linked accepted event chain is a visible integrity error, not a basis for choosing one silently.
- A pre-enrollment historical daily record with no ledger link remains outside the ledger. Correcting such a record must not synthesize a historical movement or silently backfill it; any permitted legacy-value correction needs its own preserved before/after evidence and approved correction policy. If the row contributed to a legacy-derived opening basis, changing it requires a newly versioned and explicitly approved basis/reconciliation decision; it must not mutate the prior opening basis or issued report.

The mortality source-revision, event-link, missingness, and correction mechanics above remain proposed; they do not assert that the current daily-record schema supports those capabilities, and their exact fields and migration sequencing require review. The duplicate-record business policy is approved as Product Decision 3. Existing historical rows remain untouched and are not automatically backfilled into events.

#### Future storage and schema-compatibility strategy for missingness (proposed)

The current `daily_records.mortality` column is `NOT NULL DEFAULT 0`; it cannot safely represent a missing/unavailable current value. Keep `DailyRecordMortalityRevision` authoritative: `reported` has a non-negative integer value including explicit zero, while `missing` and `unavailable` have `reported_mortality = NULL`. The current daily-record column remains a compatibility projection, not evidence of status. Once missing/unavailable is enabled, its projection for the current approved revision must also be SQL `NULL`; do not leave or write zero as a sentinel.

Enabling that storage requires a future, separately reviewed, explicitly versioned SQLite migration. Because SQLite cannot remove the existing `NOT NULL` constraint in place, the proposed migration must rebuild `daily_records` into a table definition where `mortality` is nullable and has no implicit zero default, while preserving every existing row ID and exact historical mortality value. The migration must preserve and verify all other columns, foreign-key relationships and actions, indexes, triggers, uniqueness/check constraints, and dependent schema objects; add the revision/status/lineage structures without inferring statuses or creating historical revisions/events. Perform the table replacement and schema additions atomically under the migration runner's reviewed SQLite strategy, validate row counts, IDs, exact historical values and `PRAGMA foreign_key_check`, and prove rollback leaves the pre-migration database intact on disposable empty and populated copies. Do not claim or imply this migration has been implemented.

Before that migration or feature gate can enable missing/unavailable values, inventory and update every relevant consumer of `daily_records.mortality`, including dataclass/type contracts, repositories and write validation, analytics and query aggregations, reports, exports, UI/API serialization, and any other repository callers. Consumers must read the authoritative revision status and handle a NULL compatibility projection as unknown/incomplete, never coerce it to zero or fail silently. Verify historical analytics output remains unchanged until a separately approved cutover; explicit cutover approval is required before changing its behavior. Until migration, all-consumer status-aware handling, tests, and cutover prerequisites are reviewed and accepted, all new daily-record workflows remain restricted to explicitly reported values, including explicit zero.

#### Mortality source-revision lifecycle

For each new daily record, create its initial immutable `DailyRecordMortalityRevision` in the same transaction, with the explicitly reported value and status required by the all-flock safety gate. After the approved status-aware migration and all-consumer cutover are implemented, tested and accepted, the entity may also record `missing` or `unavailable` with a NULL reported value. For a flock enrolled in the ledger, a positive `reported` revision in the active ledger period creates exactly one linked population mortality event for that reporting period; an explicitly reported zero creates no movement. Revisions for non-enrolled flocks or periods before activation remain source history and do not create or backfill ledger movements. Missing/unavailable revisions create no movement and must never be treated by the ledger as an observed zero.

Keep source-revision and correction responsibilities separate. `DailyRecordMortalityRevision` stores only the immutable source assertion and its predecessor. `PopulationCorrectionRequest` targets the exact current revision and owns the original value/status snapshot, proposed replacement value/status, required reason and requester attribution. `PopulationCorrectionDecision` owns the terminal outcome and reason, reviewer attribution, and references to the old and new revisions. An approved correction always appends the next numbered revision; it never edits the prior revision. If the targeted revision has no linked population event, approval appends the corrected source revision and updates the compatibility projection but creates no event reversal or replacement. If the targeted revision has a linked active-ledger mortality event, approval atomically reverses it and creates a replacement event only when the corrected status is `reported` and its value is positive. Correcting a zero or missing/unavailable revision to a positive value creates an event only when the flock is enrolled and the reporting period is within its active ledger boundary; otherwise it appends source history only. Rejected, invalidated or pending requests create no new accepted source revision and do not change the ledger.

Avoid cyclic foreign-key relationships: revisions reference only their prior revision; requests reference the target revision; decisions reference the request and old/new revisions; population events reference their source revision and, when created by correction, the decision. Do not store correction request/decision IDs or duplicated original/replacement values on the revision row, and do not make a decision depend on result-event IDs that themselves reference that decision. The revision chain plus request/decision links and event links provide full lineage.

`daily_records.mortality` remains a compatibility projection for existing code and analytics, not the revision history or ledger source of truth. Initialize it from an explicitly reported value; explicit reported zero is permitted and distinct from missingness. Under the future separately reviewed migration, the projection is nullable: a current missing/unavailable revision maps to SQL NULL, while historical values remain exactly as stored. **Safety gate:** until that migration and status-aware handling by every relevant consumer are implemented, tested and accepted, every new daily-record workflow—ledger-managed or non-ledger-managed—must require an explicitly reported mortality value, either a positive count or explicitly reported zero. A database default of zero is not explicit reporting. Reject a `missing` or `unavailable` selection before committing any new daily record or source revision; do not silently write/use a numeric zero sentinel or present a compatibility value as valid evidence of zero mortality. After the migration and all-consumer status-aware path are implemented, tested and accepted, missing/unavailable may be enabled only if consumers read the revision status, show mortality as unknown/incomplete, and never coerce the compatibility projection's NULL to zero.

After row creation, change the compatibility projection only as part of the approved correction transaction, alongside the immutable new revision and any applicable event-chain changes. The projection may become NULL only after the future nullable-column migration and may not be converted to an undocumented zero sentinel. Preserve all historical records' exact mortality values and existing historical analytics behavior; historical zero remains ambiguous and must not be reclassified or presented as verified zero. A status-aware consumer/cutover must preserve the historical legacy result/basis until separately approved, label old rows as unknown-provenance where appropriate, and show missing/unavailable revisions as incomplete rather than zero.

Before enabling missing/unavailable entries for any flock, require: (1) the separately reviewed, additive, versioned SQLite migration described above, including the nullable compatibility projection and exact preservation of all existing IDs/values; (2) status-aware handling in every relevant consumer, with reads driven by the revision status and unknown/incomplete output rather than zero coercion; (3) compatibility evidence that historical values and existing historical analytics behavior are preserved until explicit cutover approval; and (4) passing migration, integration and regression tests for the all-flock reported-only gate, explicit zero, NULL status/value handling, unknown status, consumer coverage, and cutover. Product-owner acceptance and technical migration review are also required. Until all criteria are accepted, enforce the reported-only gate for every new daily-record workflow.

Use one proposed `PopulationCorrectionRequest`/`PopulationCorrectionDecision` workflow for corrections targeting a mortality source revision, population event or transfer; do not create a separate mortality-only subsystem. The existing measurement correction tables are scoped to measurement observations and cannot safely represent a daily-record source revision without changing target and lineage semantics. Reuse their exact-target, terminal-decision and append-only design pattern, and share implementation infrastructure only if it preserves these revision invariants.

### 5.3 Evidence required for analytics cutover

No analytics cutover until all of the following are documented and reviewed:

- Inventory and preservation checks for every existing `daily_records` row and flock identifier, including duplicate same-day records and database copies.
- A written mapping for each metric: legacy formula, new definition, opening-basis semantics, event coverage, exclusions, null/zero handling, period boundaries, rounding and calculation version.
- A deliberate historical-data policy: no backfill, or a separately approved row-level reconciliation/import plan with provenance and explicit handling of uncertain history.
- Dual-write/link integrity evidence: every positive `reported` source revision created in an enrolled flock's active ledger period has exactly one linked ledger event; explicit-zero and missing/unavailable revisions have none; non-enrolled and pre-activation revisions are not backfilled; no event contributes twice; failed paired writes leave neither side partially committed.
- Representative parity fixtures and independent hand-calculated comparisons covering unchanged legacy outputs and expected ledger differences.
- Review of discrepancy/incomplete-coverage presentation, correction effects and traceability from each displayed result to accepted source records.
- Migration rehearsal on disposable empty and populated copies, backup/restore evidence, rollback/preservation evidence, and data-integrity checks.
- Product-owner acceptance and qualified poultry-domain review of any production metric definitions and interpretation.
- A separately approved cutover plan, communication/UI labels, rollback strategy and post-cutover monitoring.

The presence of a new table, a passing migration, or a one-time numerical match is not evidence that analytics are safe to switch.

## 6. Corrections, review and audit

### 6.1 Preserve original history

Population events are immutable after posting. Do not update quantity, kind, flock, effective time, source, or reason in place. A correction request targets an exact event, transfer header, or current mortality source revision; it states the requested corrected values and required reason and has request time and requester attribution. For mortality revisions, the request owns the original value/status snapshot and proposed replacement. A pending request does not alter population or analytics.

A terminal decision is immutable and records outcome, reason, decision time, reviewer attribution when available, and references to the old and new mortality source revisions when applicable. It does not reference resulting event IDs: approved reversal/replacement events reference the decision, avoiding a circular foreign-key dependency. Approval appends the required reversal and replacement event(s) in one transaction; rejection leaves the original effective; invalidation records why the request could no longer be applied. For a transfer, all reversal/replacement legs share the same transaction. A request to correct only one leg should be invalid.

For mortality corrections, the request/revision/decision lifecycle applies regardless of ledger enrollment. If the targeted revision has no linked population event, approval appends the replacement source revision and updates the nullable compatibility projection in the same transaction, with no population-event reversal or replacement. If it has a linked active-ledger mortality event, approval atomically reverses that event and adds a replacement only for a positive corrected reported value. A zero or missing/unavailable revision corrected to a positive value creates an event only when its flock is enrolled and the reporting period is within the active ledger boundary. Non-enrolled and pre-activation corrections never create or backfill ledger movements. All cases retain the old/new revision, request, decision, projection and applicable event lineage.

For a correction of an erroneous event, the reversal has the target event's effective time so the corrected history is reflected from the time the original was asserted; its recording time remains the later time of approval. A replacement has the reviewed effective time. If birds actually move back or otherwise change population later, record that as a new movement at the actual later effective time rather than treating it as a correction reversal. The product owner must approve any exception to this timing rule.

Use the existing measurement correction infrastructure as a **workflow precedent**, not as automatic population coverage. Its request/event pattern, exact-target semantics, immutable supersession chain, explicit terminal decisions, `ON DELETE RESTRICT` relationships, and UoW coordination are useful. It is currently value/measurement oriented, not a population event or transfer correction model. Reuse shared helpers or contracts only after demonstrating they support event-level and multi-record correction invariants; do not force transfers into a measurement-value correction shape.

### 6.2 Duplicate and concurrent submissions

- Every creation command accepts a stable idempotency key. Persist the normalized request identity/payload hash and resulting event/header ID. Same key/same payload is idempotent; same key/different payload is a visible conflict.
- Exact duplicate correction requests may be rejected or return the existing request according to an approved API contract; do not create multiple indistinguishable pending requests.
- Enforce one terminal decision per correction request and at most one accepted successor/reversal relationship for the same target transition.
- Validate eligible-current-target state, source balance and correction links inside the same write transaction as inserts.
- Use `BEGIN IMMEDIATE` for validation-plus-write invariants, following the existing Unit of Work. Add database uniqueness/foreign-key/check constraints for invariants that must survive alternate callers.
- If an event becomes stale because another correction/transfer was approved first, record an invalidated/rejected outcome with reason; do not overwrite or silently retry against a different target.

### 6.3 Actor identity limitations

Authentication is not implemented in the current local runtime. A typed or free-text actor name is self-reported operator attribution, not verified identity, authorization, independent approval or non-repudiation. Preserve effective, observed and recorded times separately. Until a trusted identity boundary exists:

- allow actor/user IDs to be absent;
- label any entered name as self-reported/local attribution;
- capture system-recorded timestamps separately from effective/observed times;
- do not claim independent reviewer separation or secure audit guarantees;
- defer privileged cross-farm, approval and role enforcement until the authorization boundary is implemented and tested.

### 6.4 Audit and calculation trace

Retain an audit trail that can explain the event graph and each calculated balance: original event/header/legs, daily-mortality source revisions, correction requests and terminal decisions, reversal and replacement links, count observations, discrepancy cases, adjustment decisions, idempotency/source references, source data, timestamps, actor attribution limitations, and calculation version. A read-only audit query should identify the exact accepted events, mortality source revisions and opening basis used for a balance, including excluded pending/rejected/superseded items and why.

Do not treat mutable status alone as history. Effective state should be derivable from immutable records and decision events. If caching snapshots is later required, snapshots must be rebuildable and carry a calculation version plus source high-watermark/event IDs; they cannot replace the ledger.

Ordinary farm-profile edits (such as display/contact details) remain ordinary updates under the profile workflow. They do not authorize overwriting consequential population events or their history. Consequential event correction requires the exact-target request/decision/reversal process.

## 7. Deletion, archival and retention

### 7.1 Existing cascade implications

The current initial schema declares `farms -> flocks` with `ON DELETE CASCADE`, and `flocks -> daily_records` with `ON DELETE CASCADE`. Existing repository APIs expose farm and flock deletion. Measurement observations reference flocks and daily records with `ON DELETE RESTRICT`; correction and review tables also use restrictive references. Thus an existing farm delete may cascade to flocks and daily records only where no restrictive measurement references prevent it; adding population history must not assume current deletes preserve history.

If population events cascade with a flock, a farm deletion could erase consequential movements and audit context. This is unacceptable for the proposed ledger. New event, transfer, observation, discrepancy, request and decision records should use restrictive references to their flock and related source history. Transfer links must prevent deletion of either endpoint while linked history exists.

### 7.2 Recommended lifecycle policy

- **Active:** eligible for new operational events.
- **Deactivated/closed:** no new ordinary events; readable historical data remains. Reopening requires an explicit operation and audit.
- **Archived:** hidden from routine active lists but retained and queryable for history/audit; archival is reversible and does not delete records.
- **Reversed:** a posted event is neutralized by an appended, linked reversal; the original remains visible and the reversal affects the derived balance. Reversal is not deletion.
- **Permanent deletion:** not a normal farm/flock/event workflow. Consider only under a separately approved legal/privacy retention policy, with authorization, documented scope, backup/retention implications, and an auditable controlled process. No universal duration is proposed here.

Never use a cascade to erase consequential population history. Before changing existing delete behavior, inventory affected FKs and repository/UI paths, establish backup/restore evidence, and produce a reviewed additive migration plan that preserves all existing records. No destructive migration or undocumented historical deletion is proposed by this design.

## 8. Proposed logical data model

This is a logical model, not SQL or a migration specification. Names and exact database types are proposals. Prefer frozen dataclasses for immutable records, repository methods for persistence, application services for workflow validation, and the existing Unit of Work for transaction boundaries. Extend existing patterns rather than creating parallel infrastructure.

### 8.1 Entities

| Entity | Core attributes and relationships | Key constraints and use |
|---|---|---|
| **Farm reporting-timezone setting** | Farm's explicitly configured IANA timezone identifier and effective-from/recorded timestamps; retain the timezone used to derive each local reporting date. | Population-ledger activation requires a configured timezone effective at activation. Never infer from the computer, server or free-text location; preserve effective-dated history and do not retrospectively assign zones or timestamps to historical records. Existing farms may remain inactive. A timezone change must not reinterpret a previously recorded daily period or issued report. |
| **Population opening basis** | `opening_id`; `flock_id`; non-negative whole-bird opening quantity; activation `effective_at`; basis kind (`new_flock_zero`, `observed_count`, `documented_record`, or `legacy_derived`); calculation version where calculated; source-record IDs; provenance/evidence; known missingness/limitations; approval reference as required by the applicable approval policy; `recorded_at`; actor/source attribution. | One active ledger-opening boundary per flock/version; immutable once used. A new flock's zero baseline precedes its initial placement. An existing-flock opening must not masquerade as a placement. Legacy-derived basis is a compatibility calculation, not physical count or reconstructed history. Evidence thresholds, approval authority and the conditions requiring an approval reference remain unresolved. Changes require correction workflow. |
| **DailyRecordMortalityRevision** | `revision_id`; exact `daily_record_id`; positive `revision_number`; nullable `reported_mortality` aggregate; status (`reported`, `missing`, `unavailable`); immutable UTC `recorded_at`; source type/reference and actor attribution; farm-local reporting date, IANA timezone and derived UTC reporting-period start/end; `previous_revision_id`. | Unique `(daily_record_id, revision_number)`; `reported` requires a non-negative whole number including zero; `missing`/`unavailable` require NULL; revision 1 has no predecessor; each later revision points to the immediately preceding revision for the same daily record; only one successor per prior revision and one chain head. Immutable after insert; correction details are owned by request/decision entities, not duplicated here. This revision is authoritative for mortality value/status; the legacy column is a nullable compatibility projection only after the separately reviewed SQLite migration. |
| **Population event** | `event_id`; `flock_id`; kind; positive whole-bird `quantity`; explicit direction only for reconciliation adjustment; UTC `effective_at` or explicit effective-period start/end and precision; immutable UTC `recorded_at`; farm-local source/reporting date and IANA timezone where period-based; reason/category; source type/reference; optional `daily_record_id` and `DailyRecordMortalityRevision.revision_id`; optional `correction_decision_id`; optional import/device reference; actor attribution; idempotency key and payload identity; transfer/discrepancy/reversal/supersession links. | Positive integer for movements; constrained kind/direction and precision combinations; valid timezone-aware effective input normalized to UTC; source FK integrity; no mutable accepted payload. A positive reported mortality revision within an enrolled flock's active ledger period creates at most one linked aggregate event; zero/missing/unavailable revisions create none. Non-enrolled/pre-activation revisions remain source history. Corrections form a linked revision/event chain. |
| **Population transfer** | `transfer_id`; source flock/farm and destination flock/farm; positive quantity; one shared UTC effective instant; `recorded_at`; source/counterparty reference; idempotency key; provenance; optional workflow state derived from decision events. | Source and destination differ; exactly one out and one in leg with same effective instant and quantity; distinct flock identities; transfer uniqueness by idempotency key. Cross-farm authorization/acceptance rules remain to be approved. |
| **Population transfer leg** | `leg_id`; `transfer_id`; `flock_id`; leg kind (`transfer_out`/`transfer_in`); positive quantity; shared UTC effective time; `recorded_at`; provenance link. | Exactly two legs per posted transfer: one out from header source, one in to header destination; no orphan, duplicate role or mismatched quantity. Both legs are committed atomically and calculated as one transfer group. Could be represented as population events directly referencing the transfer rather than a separate physical table if existing repository patterns make that simpler, while preserving these logical constraints. |
| **Population count observation** | `observation_id`; `flock_id`; optional whole-number `count` including zero; timezone-aware `observed_at` normalized to UTC; `recorded_at`; farm-local reporting date/timezone; method/protocol; count status (observed/estimated/unavailable/invalid as approved); source and recorder; coverage/limitations; evidence reference; notes. | A valid measured zero is distinct from missing/unavailable. No population effect. Method and status govern whether it can be used to open a discrepancy. |
| **Population discrepancy case** | `discrepancy_id`; `flock_id`; observation ID; comparison time; calculated balance and calculation version/snapshot/source-event references; signed difference as a derived comparison value, not movement quantity; investigation state; notes/evidence; disposition and timestamps. | Links an immutable count and the exact calculated context compared. Difference may be positive, negative or zero; it is not itself a movement. Adjustment requires a separate event and decision. |
| **PopulationCorrectionRequest** | `request_id`; exact target population event, transfer or `old_revision_id`; original value/status snapshot; proposed replacement event/revision data and value/status; required reason; requester attribution; `requested_at`; immutable system `recorded_at`; idempotency key. | Target must exist and be the eligible current target at submission/decision. Proposal is not included in balance. Transfer proposals are complete and paired; mortality requests preserve the original source assertion and proposed replacement in this entity. Preserve requests even if rejected/invalidated. |
| **PopulationCorrectionDecision** | `decision_id`; `request_id`; terminal outcome (`approved`, `rejected`, `invalidated`); decision reason; reviewer attribution; `decision_at`; immutable system `recorded_at`; references to `old_revision_id` and `new_revision_id` for mortality-revision corrections. | One terminal decision per request. For approved mortality correction, old revision is required and new revision is required; non-approved outcomes have no new revision. For non-mortality corrections, revision references are absent. Events reference the decision when applicable; the decision does not reference resulting event IDs. |
| **Population event reversal** | `reversal_id` or reversal population event ID; exact target event ID/transfer ID; correction request/decision ID; reason; effective/recorded time; source/actor attribution. | Unique target reversal as appropriate; derived effect is exact inverse of target. Transfer reversal covers both legs atomically. Reversal is append-only and cannot itself be silently removed. |
| **Population report snapshot** | `report_id`; view type; effective-time `T`; recording-time/knowledge cutoff `R` for every view; issued/generated time; calculation version; farm timezone/reporting period; opening-basis ID; exact source event/transfer/mortality-revision/decision IDs and effective/recorded timestamps; rendered result or deterministic payload; content hash; optional superseded report ID and reason. | Immutable after issue. A correction produces a new report, never a rewritten prior report. Must be possible to retrieve and verify the originally issued representation; it is not itself a population movement or balance source. |

The logical model may normalize opening records, decision events, and transfer legs differently after repository/schema review. Do not denormalize or duplicate values unless database constraints can guarantee they agree.

### 8.2 Relationships and referential rules

- Farm owns flocks; population opening basis, events, counts and discrepancy cases reference a flock.
- Actor attribution records whether an identity is self-reported operator attribution or verified by a trusted identity boundary. Preserve effective, observed and recorded timestamps as distinct values; do not describe self-reported attribution as verified identity or independent review.
- Transfer header references both source and destination flocks and their farm context; its two legs reference the header and their respective flock.
- For new ledger-managed workflows, maintain one canonical daily record per flock and farm-local reporting date. This rule must not merge or alter historical duplicates, impose a global uniqueness rule that changes legacy behavior, or deduplicate by matching date/quantity. A technical enforcement mechanism scoped to ledger-managed records remains to be designed.
- Each new daily record has an immutable `DailyRecordMortalityRevision` chain beginning at revision 1; each revision references the exact daily record and, after correction, only its predecessor. The revision stores its own authoritative reported value/status and source provenance. The daily record's `mortality` column is only the compatibility projection of the current approved revision: it may be NULL for missing/unavailable only after the future nullable-column migration, while all historical values remain unchanged.
- Preserve the source identity and provenance of multiple legitimate mortality contributions associated with a canonical daily record. The selected storage/aggregation design must ensure each contribution affects the ledger once and does not count both component contributions and an aggregate source revision/event. Resolve this technical representation before implementing the ledger-managed daily-record path.
- Daily-record mortality revisions and their correction requests/decisions can exist for enrolled and non-enrolled flocks. A ledger-linked population mortality event references the exact daily-record ID and source revision and validates the same flock/reporting period. A positive reported revision in an enrolled flock's active ledger period has at most one linked aggregate event; zero/missing/unavailable revisions have none. Non-enrolled and pre-activation revisions remain source history. If a correction targets a revision without a linked population event, it appends source history and updates the projection only; it creates no event reversal/replacement. If an event is linked, correction reverses it atomically and creates a replacement only for a positive corrected reported value. Zero/missing-to-positive creates a movement only within an enrolled flock's active ledger boundary. Correction events remain in the revision's linked audit chain and do not become independent counts.
- A count observation and discrepancy reference each other through stable IDs; a discrepancy also traces the calculation context.
- `PopulationCorrectionRequest` references the exact target and owns the original-value/status snapshot and proposal. `PopulationCorrectionDecision` references the request and, for mortality revisions, the old and new revision IDs. The new revision has no foreign key back to its request or decision. Population events reference their source revision and applicable correction decision; decisions do not point back to resulting events. This directed relationship graph preserves audit lineage without a circular foreign-key dependency.
- Consequential population FKs use `RESTRICT`-style deletion protection, not cascades. Existing cascade relationships require a separately reviewed migration and operational workflow change.

### 8.3 Indexes and uniqueness

Consider indexes supporting:

- `(flock_id, effective_at, event_id)` for balance replay and history;
- `(flock_id, recorded_at)` for audit and as-recorded review;
- `(transfer_id, leg_kind)` and `(source_flock_id/destination_flock_id, effective_at)` for transfer validation/history;
- `(flock_id, observed_at)` for count observations;
- `(flock_id, state, created_at)` or equivalent for open discrepancies/requests;
- correction target and decision lookup;
- `DailyRecordMortalityRevision` lookup by `(daily_record_id, revision_number)`, predecessor/successor and current-chain-head resolution;
- legacy event lookup by `(daily_record_id, revision_id)` with uniqueness preventing duplicate original event linkage for the same positive source revision;
- unique idempotency key within a documented client/source scope.

Use foreign keys, `CHECK` constraints and uniqueness for positive whole-bird quantities, valid event-kind/direction/status combinations, complete transfer legs, one terminal decision, valid links, consecutive immutable mortality revisions, one successor per prior revision, and one accepted reversal/successor. Do not add a blanket unique constraint on `(flock_id, date, event_kind)`; multiple legitimate events of the same kind may occur on a date.

## 9. Decision register

### 9.1 Settled by existing architecture (proposed to follow)

| Decision | Design position | Existing basis |
|---|---|---|
| Authoritative population history | Append-only event ledger; no mutable population overwrite. | `PRODUCT_ARCHITECTURE.md`, population movement ledger section. |
| Count versus balance | Preserve observed count separately; show discrepancy and coverage; no initial-count fallback as actual population. | `PRODUCT_ARCHITECTURE.md`, `ENGINEERING_STANDARDS.md`. |
| Transaction boundary | Use repositories and existing Unit of Work; validate race-sensitive invariants inside one write transaction. | `PRODUCT_ARCHITECTURE.md`, current `UnitOfWork` begins `BEGIN IMMEDIATE`. |
| Migration approach | Explicit additive versioned migration with baseline, validation, backup, preservation and rollback evidence; no implicit startup migration. | `PRODUCT_ARCHITECTURE.md`, existing migration runner. |
| Correction principle | Preserve original, require reason, exact target, immutable request/decision and accepted correction chain. | `ENGINEERING_STANDARDS.md` and existing measurement correction workflow. |
| New history delete behavior | Restrictive references and archive/deactivate rather than cascade consequential history. | Existing measurement FKs already restrict deletion; architecture mandates protecting historical records. |

### 9.2 Product-owner decision register

**PRODUCT-OWNER APPROVED — Decision 1: Opening population (2026-12-11)**

- A newly tracked flock starts with opening population zero; its first actual bird introduction is a separate initial-placement event.
- An existing flock joining the ledger has a documented opening basis at its activation boundary. Supported basis types are `observed_count`, `documented_record`, and `legacy_derived`, subject to evidence and approval requirements.
- A `legacy_derived` basis retains its source records, calculation version, and known limitations and is never labelled a verified physical count.
- Historical daily records are not automatically converted into population events.

**PRODUCT-OWNER APPROVED — Decision 2: Farm timezone (2026-12-11)**

- Every farm requires an explicitly configured IANA timezone before population-ledger activation; the timezone is never inferred from the computer or server.
- Preserve timezone configuration history and effective dates. Reporting dates follow the farm-local calendar, and reporting-period boundaries convert to UTC using the configured timezone with daylight-saving transitions accounted for where applicable.
- Do not retrospectively assign inferred timezones or timestamps to historical records. Existing farms do not have to activate the ledger immediately.

**PRODUCT-OWNER APPROVED — Decision 3: Duplicate daily records (2026-12-11)**

- Preserve historical duplicate daily records exactly; do not merge, delete, or automatically deduplicate them.
- New ledger-managed workflows maintain one canonical daily record per flock per farm-local reporting date. Corrections append immutable mortality revisions rather than create competing daily records.
- Preserve the provenance of multiple legitimate mortality contributions and ensure each contributes to the ledger only once. Never deduplicate based only on matching dates or quantities.
- Keep existing legacy behavior unchanged until the new workflow is separately implemented and accepted.

**PRODUCT-OWNER APPROVED — Decision 24: Mortality contribution policy (2026-12-12)**

- Preserve every independent mortality report with its own source identity and immutable revision history.
- Never automatically add reports merely because their dates or quantities differ.
- Only explicitly accepted additive contributions may contribute to the accepted daily aggregate and population ledger.
- Corroborating, overlapping or excluded reports must not silently increase mortality.
- Never deduplicate solely by matching date or quantity.
- Preserve zero as an explicit reported value, not a movement.
- Never count both contribution events and the aggregate compatibility projection in the population ledger.
- The exact operational and poultry-domain interpretation of individual reports remains subject to qualified review.

**PRODUCT-OWNER APPROVED — Decision 25: Transfer corrections (2026-12-12)**

- A transfer may be cancelled through exact reversals of both original movement legs.
- A replacement transfer is optional.
- Whenever a replacement is required or approved, it must have a complete matching transfer header and exactly two valid movement legs.
- Both reversals and any replacement must be handled atomically.
- No one-sided transfer correction may affect calculated population.
- Reversal-of-reversal is prohibited.

**PRODUCT-OWNER APPROVED — Decision 26: Opening-basis evidence (2026-12-12)**

- Existing-flock opening bases require appropriate typed evidence.
- Observed-count bases preserve the count observation and its method, time and limitations.
- Documented-record bases retain the exact source record/version and supporting evidence.
- Legacy-derived bases preserve source record IDs, value evidence or a reproducible manifest, calculation version and known limitations.
- Legacy-derived figures are never represented as verified physical counts.
- A new flock's zero opening basis remains separate from its first placement event.
- Exact professional sufficiency of count methods and case-specific evidence remains subject to qualified review.

**PRODUCT-OWNER APPROVED — Decision 27: Historical duplicates and canonical selection (2026-12-12)**

- Preserve every existing duplicate daily record.
- Never automatically select a historical canonical record by ID, ordering, date or quantity.
- When duplicates exist for a date, require explicit, documented selection of the canonical record for the managed workflow.
- When no safe selection is made, leave that date outside the new ledger-managed workflow.
- Do not merge, delete or backfill historical records.
- Do not impose global uniqueness on the existing `daily_records` table.

**PRODUCT-OWNER APPROVED — Decision 28: Managed mortality projection edits (2026-12-12)**

- Ordinary direct edits to a ledger-managed mortality value are prohibited.
- Managed mortality changes pass through an auditable revision/correction operation.
- Preserve the prior value, source, revision and correction history.
- The compatibility projection is derived from the accepted aggregate, not an independent source of truth.
- Existing unmanaged legacy workflows remain unchanged until a separately approved cutover.
- Mortality remains non-null in this stage.
- Privileged maintenance/repair tooling remains subject to engineering and security review.

**Product-owner approvals recorded 2026-12-11 and 2026-12-12.** Decisions 1–23 are **PRODUCT-OWNER APPROVED** as of 2026-12-11. Decisions 24–28 are **PRODUCT-OWNER APPROVED** as of 2026-12-12. These approvals do not approve the entire proposed design, any schema or migration, or the pending engineering and specialist validations in §§9.3 and 9.5.

4. **PRODUCT-OWNER APPROVED — Mortality reporting:** Require explicitly reported mortality, including explicitly confirmed zero; an untouched default zero is not confirmation. Keep missing/unavailable disabled pending the separate nullable migration.
5. **PRODUCT-OWNER APPROVED — Ledger activation:** Give every enrolled flock an explicit activation boundary. Do not automatically reconstruct historical movements. Pre-activation history may support a documented opening basis only.
6. **PRODUCT-OWNER APPROVED — Mortality timing:** A daily aggregate becomes eligible at the end of its reporting period. Never invent an exact death time. Exact period interpretation remains subject to qualified poultry-domain review.
7. **PRODUCT-OWNER APPROVED — Simultaneous events:** Results must not depend on database ID, insertion order or arbitrary row ordering. Related transfers and corrections are atomic. Exact same-boundary netting/precedence must be validated before calculation implementation.
8. **PRODUCT-OWNER APPROVED — Bird counts:** Keep observed counts separate from calculated population; clearly label estimates; capture method, observed time, recorded time and limitations. Do not automatically adjust the ledger to match an observation.
9. **PRODUCT-OWNER APPROVED — Transfers:** Use one transfer header and exactly two matching movement events: one `transfer_out` and one `transfer_in`, with matching quantity, effective time and endpoints, committed or rolled back together. Identify partial transfers as separate movements.
10. **PRODUCT-OWNER APPROVED — Cross-farm transfers:** Disable cross-farm transfers until authentication, authorization and counterparty controls exist. Same-farm functionality may be developed first.
11. **PRODUCT-OWNER APPROVED — Corrections:** Preserve originals; require an exact target and reason; pending requests do not change population; approved corrections use reversal/replacement; transfer corrections reverse both legs atomically. Do not enable reversal-of-reversal behavior without separate review.
12. **PRODUCT-OWNER APPROVED — Correction authority:** Do not claim verified identity, independent review or privileged approval before authentication and roles exist. Defer secure approval workflows until a trusted identity boundary exists.
13. **PRODUCT-OWNER APPROVED — Mortality and culling:** Keep these as distinct event types.
14. **PRODUCT-OWNER APPROVED — Other removals:** Require reason and provenance; do not use unexplained balancing entries.
15. **PRODUCT-OWNER APPROVED — Flock closure:** Preserve consequential history through deactivation/archive. Reopening requires a controlled operation.
16. **PRODUCT-OWNER APPROVED — Historical data:** Preserve existing IDs, values, duplicates and analytics behavior. Do not fabricate historical events or automatically backfill.
17. **PRODUCT-OWNER APPROVED — Mortality source ownership:** Link new daily mortality records to immutable revisions and applicable ledger events; commit related writes in the same Unit-of-Work transaction. Never count the compatibility projection and linked event twice.
18. **PRODUCT-OWNER APPROVED — Discrepancies:** Show observed-versus-calculated difference, preserve both values and provenance, and make no automatic population adjustment.
19. **PRODUCT-OWNER APPROVED — Analytics coexistence:** Preserve legacy analytics initially; clearly label legacy-basis or incomplete coverage.
20. **PRODUCT-OWNER APPROVED — Analytics cutover:** Require historical preservation evidence, parity tests, independent calculations, qualified review and product-owner acceptance before cutover.
21. **PRODUCT-OWNER APPROVED — Deletion and retention:** Restrict deletion of consequential history and prefer archival/deactivation. Exact retention duration remains subject to legal/privacy review.
22. **PRODUCT-OWNER APPROVED — User attribution:** Distinguish self-reported operator attribution from verified identity. Preserve effective, observed and recorded times separately.
23. **PRODUCT-OWNER APPROVED — Audit history:** Preserve source references, revision chains, correction decisions, event links and calculation versions. Calculated balances must be traceable to their accepted inputs.

### 9.3 Requires qualified poultry-domain or veterinary review

**PENDING — Qualified poultry-domain/veterinary validation.** Product-owner approval does not constitute professional approval.

1. Operational definitions for mortality period/time, culling terminology and categories, and which metadata are meaningful by species/production type.
2. Acceptable direct-count methods, estimated-count methods, count coverage, and time alignment for comparing a count with calculated population.
3. Interpretation of unexplained population differences and appropriate review/escalation workflows.
4. Whether flock subdivision, mixing, hatching/recruitment, sex/age cohorts, escape/predation and other population classes require further first-class events/dimensions.
5. The exact operational interpretation of the reporting period and period-end aggregate mortality for the relevant production context, and how its intraperiod precision limitation should be interpreted. The product-approved eligibility boundary does not constitute professional validation. No within-period loss timing is inferred.
6. Whether any proposed partial-period mortality evidence or partition method is valid for a flock and reporting context. Do not infer the within-period timing or split of an aggregate without qualified review.
7. Any production formula or threshold that uses these population values. No universal rule or professional approval is claimed here.

### 9.4 Safe to defer

Deferral gates implementation until the relevant domain, security and technical prerequisites are accepted; it does not remove any of the approved 16 product capabilities or the three development horizons.

- Cloud/multi-user authentication and authorization implementation, provided cross-farm transfers and secure privileged correction approvals are gated until it exists.
- Sensors, barcode/QR workflows, external integrations and automated count ingestion.
- Event snapshots/materialized balance caches; replay is the initial conceptual source of truth. This does not defer preserving immutable snapshots/manifests for any report that is actually issued.
- Advanced cohort/sex/age dimensions and new event kinds pending real producer requirements and expert review.
- Physical transfer lifecycle states if product discovery confirms a simple atomic same-farm use case first; do not defer atomicity or source/destination provenance.
- Exact permanent-retention periods until legal/privacy requirements are established.

### 9.5 Technical decisions required before migration

The following are **PENDING engineering acceptance gates**, not product-owner approvals. Resolve those applicable to the feature being migrated; unrelated deferred features do not block an otherwise approved foundation slice.

- How to represent and validate the approved effective-dated IANA timezone history and ensure configuration changes do not reinterpret existing reporting dates or periods.
- UTC timestamp precision/serialization, trusted `recorded_at` clock source, effective-period representation for aggregate mortality, and handling of ambiguous/nonexistent explicit local wall times. DST-aware conversion of reporting boundaries is approved; its implementation still requires testing.
- SQLite constraints, composite foreign keys, trigger behavior, source revision/current-projection integrity and schema validation for the approved relationships.
- `INSERT OR REPLACE` and recursive-trigger safeguards on every relevant connection; transfer posting/reversal atomicity; and atomic Unit-of-Work writes.
- Chronological balance validation and order-independent calculation. The exact same-boundary netting/precedence policy remains a gate before calculation implementation.
- How to persist immutable report output/manifests, knowledge cutoffs, calculation versions and exact source IDs so an issued report can be reproduced.
- How to enforce one canonical daily record per flock/local reporting date only for ledger-managed writes while preserving historical duplicates and legacy behavior; how to store multiple legitimate mortality contributions' provenance and include them exactly once.
- The separately reviewed SQLite table-rebuild strategy for making the compatibility `daily_records.mortality` column nullable without losing or altering any historical ID/value, including preservation and verification of dependent schema objects, foreign keys, indexes and triggers. This remains blocked until proven against populated database copies.
- How migration and application feature gating enforce explicitly reported mortality for all new daily-record workflows until the nullable projection and all-consumer status-aware handling are implemented, tested and accepted; how activation boundaries and partial-period evidence are represented without backfilling pre-activation mortality.

## 10. Testing and acceptance design

No tests are changed by this design. Implementation should add focused tests to the repository's existing test structure and use disposable SQLite databases; tests must not open or modify a developer's local production-like database.

### 10.1 Unit/domain tests

- Balance arithmetic for opening basis plus multiple placements, removals, and ordered event types.
- As-recorded versus current effective-time queries before and after a later correction approval; verify the earlier report snapshot remains byte-for-byte/payload-identical and a reissued report has a new ID and lineage.
- Same-effective-time batches with mixed inflows/outflows; event insertion/ID order does not change arithmetic or validity. The running balance remains non-negative, and tests must follow the reviewed same-boundary netting/precedence policy rather than assume an unapproved ordering rule.
- Daily aggregate mortality is excluded before its reporting period completes and becomes eligible at its UTC period-end boundary. Test period-end interactions with exact-time movements only after qualified interpretation and the exact same-boundary netting/precedence policy are reviewed.
- Reordering inserts or changing database IDs for the same accepted event set yields the same calculated balance and validity decision.
- Activation at a farm-local reporting-period boundary uses only completed pre-activation periods in an explicitly versioned legacy-derived opening basis; those source rows are not also replayed as ledger events, and the next eligible mortality period is not deducted from opening twice.
- Verify ledger activation is rejected until the farm has an explicitly configured IANA timezone effective at activation, while an existing unactivated farm may remain without one. Verify timezone history/effective dates, farm-local reporting dates, UTC boundary conversion across daylight-saving transitions, and that no timezone or instant is inferred for historical records.
- Mid-period activation must not apply the containing period's full mortality aggregate. Test any partial-period behavior only after its activation procedure and evidence rules receive the required review; do not assume activation automatically defers to a boundary or that a subperiod split is valid.
- Every new daily-record path, for ledger-managed and non-ledger-managed flocks, rejects missing/unavailable status before row creation until the nullable-column migration and status-aware handling by all relevant consumers are implemented, tested and accepted; explicitly reported zero remains accepted. After the approved cutover, missing/unavailable displays as unknown/incomplete and never as zero mortality.
- Corrected event graph counts the replacement once and does not double-count the superseded original; pre-correction as-recorded result still includes the original.
- Distinguish exact-instant movements from period-precision daily mortality; point-in-time queries inside an aggregate period disclose insufficient time resolution.
- Distinguish initial placement from opening population and prove no double count.
- Verify a new flock has a zero opening basis and a separate initial-placement event for its first actual introduction. For existing-flock activation, verify a documented basis uses one of the approved types and satisfies its configured evidence/approval requirements; a legacy-derived basis retains source IDs, calculation version and limitations and is never represented as a verified physical count.
- Verify historical daily records are not automatically converted into population events.
- Transfer-in and transfer-out effects; same-farm eligibility; cross-farm posting remains disabled until authentication, authorization and counterparty controls exist; partial transfers are separately identified movements.
- Mortality and culling remain separate event kinds and both reduce population once.
- Sales and other removals reduce population once and require valid reasons/provenance.
- Positive integer quantity validation; reject zero/negative/fractional movement quantities and invalid adjustment direction.
- Reconciliation increase/decrease requires reason and discrepancy linkage; no automatic adjustment from a count.
- Direct observed count does not change calculated balance; zero observation is valid; missing/unavailable is not zero.
- Compare counts only at compatible times; discrepancy arithmetic preserves both sources.
- Pending/rejected correction has no effect; approved reversal/replacement changes derived balance while preserving original.
- Reversal cannot exceed/partially alter its target; transfer correction reverses both legs.
- Duplicate idempotency key replay and conflicting-payload reuse; competing approvals allow only one accepted successor.
- Backdated event replays affected history and rejects a negative intermediate balance.

### 10.2 Repository and service tests

- Dataclass/repository round trips preserve IDs, event kind, positive quantity, direction, effective/recorded times, source links and actor attribution.
- Persist report cutoff, calculation version, opening basis, source IDs, UTC effective/recorded times and result/hash; retrieve the immutable original after later corrections.
- `DailyRecordMortalityRevision` preserves only its exact daily-record ID, immutable ID/number, reported value/status, source/actor/recording time and predecessor. `PopulationCorrectionRequest` owns original value/status and proposed replacement; `PopulationCorrectionDecision` links the old and new revisions and records outcome/reason/reviewer.
- Revision constraints reject duplicate/non-consecutive numbers, cross-record predecessor links, forks, edits to prior revisions, reported status with NULL, and missing/unavailable status with a numeric reported value. After the approved nullable-column migration, verify missing/unavailable projects to SQL NULL, never zero; correction/request/decision/event references are acyclic as specified in §8.2.
- Initial daily-record creation creates exactly one revision 1; each approved correction appends exactly one next revision, while rejected/invalidated requests append none.
- For new ledger-managed writes, enforce one canonical daily record per flock and farm-local reporting date; corrections append immutable revisions to that record rather than creating competing rows. Preserve historical duplicates and legacy behavior unchanged until the new workflow is separately implemented and accepted.
- Preserve stable identity and provenance for multiple legitimate mortality contributions associated with a canonical record, and verify each is included exactly once without counting both contribution components and their aggregate/revision/event.
- Daily-record source revision uniqueness: one positive accepted aggregate contribution per exact canonical row/revision in an enrolled flock's active ledger period; non-enrolled/pre-activation revisions are not backfilled; zero creates no event; retry is idempotent and conflicting payload is rejected.
- Mortality corrections preserve prior source values and update the compatibility projection only on approval: linked active-ledger positive-to-positive creates a reversal and replacement; positive-to-zero/missing creates a reversal only; an unlinked revision correction appends source history without event reversal/replacement; zero/missing-to-positive creates a population event only within an enrolled flock's active ledger boundary.
- Missing/unavailable mortality status is distinct from explicit zero; its revision value and, after migration, compatibility projection are NULL; no consumer may coerce NULL to zero. Legacy historical zero is not inferred as verified zero or missing.
- Timezone-aware instants normalize to UTC; farm-local dates/period bounds are stable across timezone changes and daylight-saving transitions; naive, nonexistent or unresolved ambiguous local times are rejected.
- Foreign keys/check constraints reject orphaned, malformed, mismatched or incomplete transfer data.
- Unique constraints prevent duplicate legacy mortality links, transfer legs, decisions and correction transitions.
- Service validation is performed inside the Unit of Work transaction with writes; test stale source balances and stale correction targets.
- Repositories share the Unit of Work connection and never commit independently.
- Farm/flock archival/deactivation preserves events; delete attempts are restricted when consequential history exists.
- Audit query explains an event chain, correction trail, opening basis, and exact event set used in a calculated balance.

### 10.3 Integration, transaction and concurrency tests

- Placement through balance query; multiple placement batches and each removal type.
- Transfer posting creates header and both legs; injected failure at each write stage rolls back all records.
- Cross-farm transfer constraints follow the approved policy and do not allow unpaired effects.
- Positive reported daily-record mortality in an enrolled flock's active ledger period plus its linked population event is counted once in the ledger and once in unchanged legacy analytics; non-enrolled/pre-activation revisions are not backfilled. Corrections for revisions without linked events update source history/projection only; corrections with linked active-ledger events atomically reverse and conditionally replace; zero/missing-to-positive creates an event only within the active boundary.
- Every new daily-record path rejects missing/unavailable status before legacy daily-record and revision writes, regardless of flock ledger enrollment, until the nullable-column migration and status-aware handling by all relevant consumers are implemented, tested and accepted. Explicit reported zero remains accepted and distinguishable. After approved cutover, missing/unavailable is shown as unknown/incomplete, not valid zero mortality.
- Before-period-end, at-period-end and after-period-end balances test the approved period-end eligibility boundary. Exact-time movements sharing that boundary must be order-independent; test their netting/precedence only after the remaining same-boundary policy is validated.
- Activation at an explicit boundary does not create events from earlier mortality rows; those rows may support a versioned opening basis only. Mid-period activation never deducts the containing full-period aggregate; any partial-period movement remains gated pending reviewed procedure and evidence.
- Historical duplicate daily records remain unchanged and are not automatically linked or converted to population events. For new ledger-managed writes, verify only one canonical row is maintained per flock and farm-local reporting date, with legitimate contributions separately traceable and included exactly once; matching dates or quantities alone never trigger deduplication.
- Inject failure after either daily-record or linked-event write; both writes roll back. Inject failure during correction after each write; source projection, correction decision and reversal/replacement all roll back.
- Same-time incoming/outgoing transfers use one header and two atomic legs. Validate order-independent results and the non-negative invariant under the reviewed same-boundary policy; do not assume a causal sequence or netting precedence that has not been validated.
- Backdated event or correction revalidates every affected later bucket; invalid corrected chronology is not committed.
- Duplicate daily records and mismatched legacy/event links fail visibly without partial writes.
- Correction of a regular event and a transfer is atomic; rejection/invalidation preserves the original and does not change accepted balance.
- Concurrent duplicate submissions, source-balance race, and competing correction approvals yield one valid result; no negative balance or duplicate accepted successor.
- Failure after any consequential write rolls back request/decision, reversal, replacement, transfer legs and linked daily-row changes as one transaction.

### 10.4 Migration and preservation tests

Before any implementation migration is approved:

- Apply to an empty supported database copy; validate schema, constraints, FKs, indexes, migration checksum/ledger and foreign-key enforcement.
- Apply to populated copies containing farms, flocks, daily records (including zero and nonzero mortality, duplicates where supported), and existing measurement/correction history. For the future nullable-column migration, exercise the reviewed SQLite table rebuild specifically.
- Assert every pre-existing row, identifier, and exact historical mortality value remains unchanged; verify dependent foreign keys, indexes, triggers and constraints, run `PRAGMA foreign_key_check`, and verify no inferred historical revisions or movement rows were created.
- Verify new timezone/source-revision/report-snapshot structures do not alter historical daily-record values, misclassify zero, or create automatic population events. Verify the future nullable projection accepts NULL only for a status-aware missing/unavailable current revision and retains explicit zero as zero.
- Verify the reported-only gate is in force for all new daily-record workflows until the nullable-column migration and all-consumer status-aware handling are implemented, tested and accepted; no migration or feature flag may enable missing/unavailable writes while any consumer interprets the compatibility field as a required numeric mortality value.
- For boundary and mid-period activation fixtures, verify pre-activation daily mortality is not backfilled or deducted after opening; legacy-derived opening inputs carry their source IDs/version, and an unpartitioned partial-period aggregate remains excluded/unresolved.
- Verify historical `daily_records.mortality` values and their existing legacy analytics outputs are unchanged by migration; old zero values are not automatically assigned `reported`, `missing` or `unavailable` revisions.
- Verify rollback on migration failure leaves the pre-migration copy intact and migration ledger accurate.
- Verify rerun/idempotency behavior as specified by the repository migration runner; verify migration checksum protection.
- Test cascade/restrict behavior explicitly on disposable copies, including farm deletion with flocks and histories.
- Rehearse verified backup and restore; compare row counts and integrity checks before/after.

### 10.5 Acceptance gates

H1.1 population design is ready for implementation only when:

- Product owners resolve the workflows and compatibility decisions relevant to the feature slice being accepted; unrelated deferred decisions do not gate the initial foundation.
- Qualified poultry-domain reviewers validate the mortality-period, partial-period or metric conventions used by that slice; review is recorded rather than presumed.
- The logical schema and correction/transfer constraints are reviewed against existing repository and migration patterns.
- Tests cover arithmetic, legacy coexistence, rollback, migration preservation and concurrency as above.
- All population displays label opening, calculated, observed and unresolved/incomplete data separately.
- Existing analytics remain unchanged until the cutover evidence in §5.3 is accepted.

## 11. Implementation prerequisites

Implementation is feature-scoped. Product-owner Decisions 1–28 are recorded as approved with their stated dates, but the design remains proposed; complete the relevant pending specialist and engineering gates before implementing each feature. The initial population foundation should prioritize:

1. **Opening balance and activation:** implement the approved new-flock zero plus separate initial-placement behavior, existing-flock basis types and explicit activation boundary. Preserve evidence, calculation version and limitations for legacy-derived bases. Do not automatically reconstruct history. Resolve the technical activation-boundary procedure and any mid-period treatment before enabling it.
2. **Mortality compatibility:** enforce explicit reported mortality (positive or explicit zero) for every new daily-record workflow, regardless of flock ledger enrollment, until a separately reviewed nullable-column SQLite migration and status-aware handling in every relevant consumer are implemented, tested and accepted. Preserve historical IDs, values and analytics; do not backfill. Missing/unavailable remains blocked until migration, consumer, display and compatibility tests plus explicit cutover approval are accepted.
3. **Reporting-period and time handling:** implement the approved farm-local reporting date, effective-dated IANA timezone, UTC boundaries, DST handling and period-end mortality eligibility. Qualified poultry-domain review of exact period interpretation and engineering validation of timestamp/storage details remain gates. Do not invent exact death times or implement calculations before specialist review.
4. **Population calculations and correction invariants:** implement approved event/source ownership, contribution provenance and exactly-once inclusion; determine their technical storage/enforcement mechanism. Preserve existing duplicates and legacy behavior. Related transfers and corrections are atomic, and results cannot depend on IDs or insertion order. Validate exact same-boundary netting/precedence before calculation implementation.
5. Inventory historical duplicate rows on disposable copies and verify they remain unchanged; preserve the legacy `allow_duplicate` behavior until the new ledger-managed workflow is separately implemented and accepted.
6. Preserve calculation traceability and distinguish self-reported attribution from verified identity. Defer secure approval roles until a trusted identity boundary exists; restrict consequential deletion and use archive/deactivation. Resolve report snapshot and legal/privacy retention implementation details before their features.
7. Design additive, versioned migrations with preservation and rollback rehearsal on empty/populated disposable copies; do not enable a feature's new status or reporting semantics before its applicable migration, implementation and compatibility evidence are accepted.
8. Add focused domain, repository, transaction, chronological-balance and migration tests before wiring population results into analytics or UI; preserve existing legacy behavior until the relevant cutover is approved.
9. Keep cross-farm transfers disabled until authentication, authorization and counterparty controls are implemented and tested; same-farm functionality may be developed first.
10. Keep sensors, external integrations and other deferred capabilities gated until their own product, poultry-domain, data-provenance, security and technical prerequisites are approved. Deferral does not remove them from the approved long-term product scope.

## 12. Repository references reviewed

The following existing files were reviewed as architectural and implementation context. Their current behavior is not changed by this proposal.

- [PRODUCT_ARCHITECTURE.md](PRODUCT_ARCHITECTURE.md) — population movement ledger, transfer/sales relation, repositories/Unit of Work, additive migrations, correction and population calculation principles.
- [ENGINEERING_STANDARDS.md](ENGINEERING_STANDARDS.md) — consequential record corrections, missing-versus-zero, calculation traceability, production formula review.
- [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md) — H1.1 objectives, legacy preservation, tests, acceptance and completion evidence.
- [MASTER_PRODUCT_BLUEPRINT.md](MASTER_PRODUCT_BLUEPRINT.md) — poultry production scope and requirement for named, defined calculations.
- [app/database/connection.py](app/database/connection.py) — current `farms`, `flocks`, `daily_records` schema and cascading foreign keys.
- [app/database/models.py](app/database/models.py) — existing dataclass conventions and immutable measurement/correction models.
- [app/database/repositories.py](app/database/repositories.py) — farm/flock/daily-record repositories, current deletion methods and measurement persistence patterns.
- [app/database/unit_of_work.py](app/database/unit_of_work.py) — shared connection, repository coordination, `BEGIN IMMEDIATE`, commit/rollback behavior.
- [app/database/migrations/runner.py](app/database/migrations/runner.py) — explicit migration registry, baseline/checksum validation, transactional migration strategy.
- [app/database/migrations/versions/add_measurement_observations.py](app/database/migrations/versions/add_measurement_observations.py) — append-only observation schema and restrictive references to flocks/daily records.
- [app/database/migrations/versions/add_correction_quality_review.py](app/database/migrations/versions/add_correction_quality_review.py) — correction request and immutable decision/review event patterns with restrictive foreign keys.
- [app/services/measurement_correction_service.py](app/services/measurement_correction_service.py) — exact-target correction request, eligibility checks and transaction-coordinated successor behavior; explicitly not population-event coverage.
- [app/services/farm_service.py](app/services/farm_service.py) — daily-record creation, duplicate-date option, and cumulative-mortality validation against initial count.
- [app/services/analytics_service.py](app/services/analytics_service.py) — existing current-size/mortality metrics derived from initial count and daily-record mortality.

## 13. Unresolved decisions summary

Product-owner Decisions 1–23 are approved as recorded in §9.2, dated 2026-12-11. Product-owner Decisions 24–28 are approved as of 2026-12-12. The overall domain design remains **PROPOSED — REQUIRES REVIEW**. Pending specialist validation includes operational mortality-period and culling definitions, direct/estimated count methods, discrepancy interpretation, species/production-specific population categories, professional interpretation of corroborating/overlapping mortality evidence, and production formulas/thresholds. Pending engineering acceptance includes SQLite constraints/FKs/triggers, revision/current-projection integrity, `INSERT OR REPLACE` and recursive-trigger safeguards, transfer/reversal atomicity, chronological validation and same-boundary netting/precedence, migration rollback and populated-data preservation, correction/transfer UnitOfWork implementation, managed canonical-row concurrency and the nullable mortality rebuild plus all-consumer cutover. Cross-farm posting and secure approval roles remain disabled pending authentication/authorization/counterparty controls. Exact retention duration remains subject to legal/privacy review. These pending gates are not professional approvals or blanket product decisions; see §§9.3–9.5 and §11.

**No implementation or migration is authorized by this document. It remains a proposed design awaiting the applicable specialist and technical reviews.**

## 14. H1.1.5.2 — Population schema remediation design

**Status: PROPOSED — REQUIRES PRODUCT, DOMAIN AND ENGINEERING REVIEW.** This section responds to the H1.1.5.1 acceptance review. Product-owner Decisions 1–28 are retained with their original approval dates. This section does not approve a poultry/veterinary rule, accept migration `0003`, or authorize implementation. Where the proposed storage mechanics below differ from §5.2 or §8, this remediation proposal supersedes the earlier *technical representation only*; approved population meaning and legacy-preservation rules remain unchanged.

### 14.1 Findings and proposed disposition

| H1.1.5.1 finding | Proposed resolution | Gate |
|---|---|---|
| Daily mortality revisions retain one `source_reference` and cannot represent independently sourced contributions. | Add contribution identity and immutable contribution revisions; retain a separate aggregate revision/projection and explicit membership from aggregate revisions to the contribution revisions they include. Link each accepted, positive contribution revision to no more than one population event. | Decision 24 approves independent provenance and prohibits silent date/quantity deduplication or unapproved aggregation. Qualified poultry-domain review remains required for operational interpretation of additive versus corroborating/overlapping reports. |
| An event-target correction decision can authorize an unrelated replacement event; a replacement can be created without reversing an existing mortality event. | Bind every correction effect to the exact request target and expected target revision. Use `population_correction_effects` and `population_correction_completion_markers`. An accepted effect set is visible to population reads only after all required effects validate. | Engineering acceptance of target-specific constraints, uniqueness and transaction tests. |
| Transfer corrections do not enforce paired reversals and exact replacement correspondence. | Represent the correction of a transfer as one `population_correction_effects` set targeting the exact header and both exact original leg IDs. Require both reversals and, if the approved correction calls for a replacement, a complete matching replacement transfer before the `population_correction_completion_markers` row is written. | Decision 25 approves cancellation by paired reversal and optional complete replacement; engineering acceptance of atomic operation remains pending. |
| The migration permits a reversal without its domain-required reason. | Require a non-empty reason on every reversal row as well as on its correction request. | Engineering acceptance; no new domain rule. |
| Opening-basis rows do not require sufficient typed evidence/source rows. | Require evidence by basis type through `population_opening_basis_sources`, typed internal links where the source is internal, and a captured evidence snapshot/version for calculated bases. | Decision 26 approves the evidence categories; exact sufficiency and count-method validation remain subject to qualified review. |
| Timezone names are only non-empty text and older effective settings can be inserted later. | Validate IANA names at the application boundary; prohibit ordinary backdated timezone-setting inserts; store the timezone-setting identity and already-converted UTC bounds on each period assertion. | Engineering acceptance of the SQLite guard and timezone database behavior. |
| Current-pointer triggers validate an already-updated compatibility value but do not own/update the projection. | Define one Unit-of-Work write path that updates contribution revisions, aggregate revision/current pointer, `daily_records.mortality`, and any applicable movement events as a single transaction; add managed-row consistency guards and a pre-commit invariant check. | Engineering acceptance; do not change the legacy default or make mortality nullable here. |
| No database-enforced canonical row exists for ledger-managed flock/date writes. | Add the scoped `ledger_daily_record_keys` registry for managed records only. Do not add a global unique constraint to `daily_records`; do not automatically select, merge or deduplicate historical duplicates. | Decision 27 requires explicit documented selection or managed exclusion; engineering acceptance of concurrency remains pending. |

### 14.2 Mortality contribution model and options

The canonical daily record is a compatibility/reporting-period aggregate, not proof that its value came from one source. Preserve the distinction between an individual source assertion, the accepted current assertion for that source, the aggregate used for the reporting record, and the ledger movement.

**Option A — aggregate-only revision plus contributor manifest.** Store immutable individual contribution revisions and an immutable membership manifest for each daily aggregate revision; link one population event to each positive aggregate revision. This preserves source detail and avoids generating a separate event for every contributor. A correction to any contributor requires a new aggregate snapshot and may require reversing/replacing the entire aggregate event. This is auditable but makes independent contribution corrections and event lineage more complex.

**Option B — one event per accepted contribution revision (recommended for review).** Store each independently identified contribution and its immutable revisions. The daily mortality projection is the aggregate of the explicitly accepted contribution revisions under a versioned aggregation policy. A positive contribution revision in an enrolled flock’s active period maps to at most one event whose quantity is that revision’s own asserted contribution. The ledger reads those linked contribution events only; it never also adds the `daily_records.mortality` aggregate or an aggregate-level event. Correcting one contribution reverses that contribution’s exact linked event and creates a replacement only for a positive successor. Other contribution event histories remain intact. A single whole-period assertion is stored as one contribution; it is not split into guessed component events.

Option B gives each contribution an independent source, quantity, actor attribution, recorded time, revision chain and correction target. It also avoids repeatedly replacing a whole daily aggregate when one contributor changes. Its material trade-off is that an approved aggregation policy must identify which source assertions are additive and which are corroborating, overlapping, superseded or excluded. **The schema must not assume that same-date or same-quantity assertions are duplicates, nor assume that every source report is additive.** Until that policy is approved, a contribution’s inclusion in the aggregate and its eligibility to create a movement remain unresolved; do not enable a calculated population result based on an unreviewed aggregation.

**Option C — pack source identities into a JSON/text field or keep only the current total.** Reject. This cannot reliably enforce per-contribution idempotency, exact source revision links, independent correction lineage, or relational audit queries.

Proposed logical relationships for Option B:

```text
ledger_daily_record_keys             1 -> 1 canonical daily_records row
daily_records                        1 -> N daily_mortality_contributions
daily_mortality_contributions         1 -> N daily_mortality_contribution_revisions
daily_mortality_contributions         1 -> 1 daily_mortality_contribution_current
daily_records                        1 -> N daily_mortality_aggregate_revisions
daily_mortality_aggregate_revisions  N -> N exact contribution revisions
                                     via daily_mortality_aggregate_memberships
contribution revision                 0 -> 1 population mortality event
daily_record_mortality_current        -> accepted daily_mortality_aggregate_revision
                                          on (daily_record_id, revision_id)
daily_records.mortality               <- accepted aggregate compatibility projection
```

The existing `DailyRecordMortalityRevision` domain contract maps to `daily_mortality_aggregate_revisions`, not to a separate `daily_record_mortality_revisions` persistence entity. An aggregate revision is therefore the immutable implementation of the domain revision contract: it retains the exact daily record, aggregate status/value, revision number, predecessor, reporting period, timezone, recording provenance and aggregation manifest. Individual source assertions remain independently persisted in `daily_mortality_contributions` and `daily_mortality_contribution_revisions`; they are not folded into or duplicated in the aggregate revision table.

`daily_record_mortality_current.revision_id` references `daily_mortality_aggregate_revisions.revision_id`. The relationship is composite so `(daily_record_id, revision_id)` must identify the same aggregate revision's daily record. `daily_records.mortality` is the non-null legacy compatibility projection of that current aggregate; its value is updated only by the managed Unit-of-Work transaction.

Each contribution identity has a stable ID, canonical daily-record ID, source namespace/reference or client idempotency identity, and creation/recorded provenance. Each immutable contribution revision has its positive whole-bird quantity or explicitly reported zero, revision number/predecessor, source reference, actor attribution, `recorded_at`, and correction lineage. Use an all-or-none source idempotency key and payload hash; the key identifies a submission, not a date/quantity deduplication rule. A current pointer identifies the accepted revision for each contribution. Rejected/pending changes do not become current.

Each immutable aggregate revision stores the canonical daily-record ID, reporting date, configured timezone-setting ID, UTC period bounds, computed total, aggregation-policy/version identifier, and an immutable manifest of the exact contribution revisions and dispositions used. A membership row references exact contribution revision IDs and records the approved inclusion disposition. A validator checks that the aggregate is consistent with the accepted members under that versioned policy. The current aggregate pointer identifies the daily compatibility projection. Unique constraints prevent a contribution revision appearing twice in one aggregate manifest and prevent a contribution revision from linking to multiple original movement events.

Zero is an explicit reported contribution or aggregate value, not missingness. A zero contribution remains auditable and creates no population event. Missing/unavailable mortality remains disabled until the separate nullable migration and all-consumer cutover. No historical daily row or measurement observation is automatically converted into a contribution.

### 14.3 Contribution and aggregate lifecycle

1. In one Unit-of-Work transaction, verify that the flock is enrolled, its timezone is configured, the reporting date is valid under that configuration, and the exact canonical daily-record key is available.
2. Insert or idempotently retrieve the stable contribution identity. A same-key/same-payload retry returns the prior result; same-key/different-payload reuse fails. Distinct identities are retained even if dates or quantities match.
3. Append the source contribution revision. For a correction, require the exact expected current revision and an approved decision; never update the source revision in place.
4. Resolve inclusion/disposition only under the approved aggregation policy. Append an aggregate revision and immutable membership manifest; update the contribution current pointers and aggregate current pointer.
5. Set `daily_records.mortality` to that accepted aggregate total, including explicit zero. This column remains non-null with its existing default in this stage. A separately managed projection consistency guard and the Unit-of-Work pre-commit validation require it to match the aggregate pointer.
6. If the flock is enrolled, the contribution is accepted as additive, positive, and within the approved ledger boundary, append one linked population event for that exact contribution revision. Do not create a second event for the aggregate or count the compatibility projection. A contribution not classified as additive does not silently become a movement.
7. Verify aggregate membership and total, current pointers, projection value, decision/effect relationships, event source link and foreign keys before commit. Any failure rolls back the entire write set. The exact mortality period eligibility remains period-end as product-approved; professional interpretation and same-boundary calculation semantics remain pending.

### 14.4 Exact correction authorization and effect lifecycle

The request is an immutable proposal, not an effect. It stores one exact target kind/ID, expected target revision or event-chain head, canonical before-state snapshot/hash, proposed payload/version, reason, requester attribution, and requested/recorded times. Target identifiers remain restrictive foreign keys. A stale target/head invalidates the request for application; do not silently retarget it.

The terminal decision references exactly one request. For mortality contribution corrections, it also records the exact old and successor contribution revision IDs; the successor must be the direct next revision of the same contribution. For movement corrections, the decision/request target identifies the exact original event or transfer header. A database uniqueness rule plus `BEGIN IMMEDIATE` and an in-transaction head check allow at most one accepted correction from a given expected head. Competing stale requests are rejected/invalidated or re-reviewed; they do not both become accepted successors.

Record correction effects as an immutable effect set with roles and exact target/result identities. The effect set must be type-specific: an event correction identifies its exact target event; a mortality correction identifies its exact contribution revision; a transfer correction identifies its exact header and both original leg IDs. Composite foreign keys and triggers validate target-to-request-to-decision relationships, matching flock, positive quantity, precision and effective bucket, and the required reversal/replacement roles. A replacement event must explicitly identify the target it replaces and the same approved decision; it cannot be authorized merely because a request happens to target some event.

Use `population_correction_completion_markers` as an immutable correction-completion marker. Population queries treat `population_correction_effects` as accepted only when the marker exists and its effect set is complete. For an active linked contribution correction, require the old event’s exact reversal and, when the corrected contribution is positive, one replacement linked to the successor revision. A zero correction requires reversal only. A source correction with no active linked event updates source/aggregate/projection history but creates no historical movement. Pending/rejected requests create no accepted effect.

SQLite can enforce restrictive target FKs, one target per request, one decision per request, unique event reversals, event/revision identity, positive quantities, matching row-level fields and unique accepted heads. It cannot infer operator authority, validate a legal business payload without a defined contract, or safely coordinate multi-row application semantics solely through independent statements. The repository/Unit-of-Work operation must use one connection and one transaction, acquire the writer reservation before checking the head, create all revisions/projection/effects/marker together, verify the final manifest, and roll back on any mismatch. An incomplete effect set without a completion marker is not a population change.

Actor fields express self-reported, system or imported attribution only; they do not establish verified identity, independent approval or privileged authority. Secure correction approval remains disabled until authentication and roles create a trusted identity boundary. Do not permit reversal-of-reversal.

### 14.5 Paired transfer correction lifecycle

A transfer correction targets the exact original transfer header and its one posted outgoing and one posted incoming event. The approved effect manifest in `population_correction_effects` references both original event IDs; both reversal rows use the same decision and target their corresponding legs with positive quantities, the original flock, and the original effective bucket. The `population_correction_completion_markers` row is created only after both reversals validate. Cancellation is complete with both reversal legs and no replacement. If the approved correction includes a replacement transfer, its new header and exactly two legs must correspond to the authorized correction payload, with matching quantity, source/destination flocks and effective time, and its own complete posting marker. Decision 25 approves this cancellation-or-optional-replacement policy; exact replacement scope remains an engineering payload-validation gate.

All decision, reversal, optional replacement header/legs, posting markers and related source/projection changes execute in one Unit-of-Work transaction. The completion guard refuses an incomplete or mismatched pair; the calculation reads neither correction leg as effective until the correction marker exists. Injected failure on either reversal or replacement leg rolls the transaction back, leaving both original legs active and no partial correction marker. The standard transfer-posting same-farm guard remains in force; cross-farm transfers remain disabled pending authentication, authorization and counterparty controls. No same-effective-time precedence is defined here.

### 14.6 Opening evidence and timezone integrity

Opening-basis evidence is typed and reviewable:

- `new_flock_zero`: opening population is exactly zero; no physical-count evidence or legacy history is inferred. The first placement is a separate event.
- `observed_count`: require a link to an immutable valid count observation at the opening boundary, including the method, observed/recorded times, actor/source, coverage limitations and evidence. An estimated or incomplete count is not silently treated as a direct observed count; its admissibility requires the relevant product/domain review.
- `documented_record`: require a typed reference to the exact record/version and its snapshot/evidence, date/time basis, limitations and the reason it is accepted for the boundary. Do not represent a documentary value as a verified physical count.
- `legacy_derived`: require a versioned calculation identifier, all exact input row IDs and value snapshots or a reproducible manifest/hash, explicit inclusion/exclusion rules, known limitations, approval reference and recorded actor/time. It establishes a compatibility-derived opening basis only, not reconstructed historical movements or a verified live count.

Use typed evidence relationships with FKs for internal observations/daily records and explicit external evidence references for documents; do not treat a polymorphic text ID as an FK. Existing-flock evidence and approval references must be required and validated according to the selected basis. Until trusted identities exist, approval attribution remains self-reported and cannot be described as verified.

Validate timezone names with the standard-library IANA `zoneinfo` database at the application boundary and reject unknown/non-IANA identifiers before recording. Keep timezone-setting rows immutable. Ordinary changes are append-only and effective only at an explicit non-retroactive boundary; reject an inserted setting that precedes or revises an existing effective boundary. A separately reviewed historical correction must preserve the prior setting and identify its approval; it must never silently reinterpret existing reporting dates. Persist timezone-setting ID/name, farm-local date, already-converted UTC start/end, and recorded time with each relevant report/revision/event. Compute local-date start and next-date start independently so DST days are not assumed to be 24 hours. Detect ambiguous/nonexistent local wall times rather than choosing an offset silently. The technical boundary algorithm is an engineering gate; mortality-period meaning and culling definitions remain for qualified poultry/veterinary review.

### 14.7 Compatibility projection and scoped canonical row

`daily_records.mortality` remains a non-null integer with its existing zero default and remains a compatibility projection, not the ledger source of truth. Only the ledger-managed Unit-of-Work command owns updates for registered canonical rows. It derives the projection from the aggregate revision selected by `daily_record_mortality_current.revision_id`; the pointer's composite relationship to `daily_mortality_aggregate_revisions` prevents a revision belonging to another daily record from being selected. It does not permit an independent ordinary edit to become the source revision. A trigger may reject changes to the mortality value for a registered row unless the value equals its current accepted aggregate, while legacy/unregistered rows retain existing behavior. The same transaction validates current aggregate, contribution membership, projection and event links before commit. No missing/unavailable state is written in this stage.

Do not add `UNIQUE(flock_id, record_date)` to `daily_records`. Add a separate ledger-managed canonical-key registry keyed by `(flock_id, farm_local_reporting_date)`, containing one exact `daily_record_id` and effective timezone-setting ID. A composite FK and insert trigger verify that the selected daily row belongs to the flock and has the registered local date. The registry’s unique key serializes concurrent ledger-managed creation without changing legacy rows. For existing dates with duplicate rows, require a controlled explicit choice of canonical row or leave the date outside the managed workflow; never choose by ID, merge rows, or deduplicate by matching date/quantity. Do not backfill the registry for history automatically.

### 14.8 Decisions and acceptance gates

Product-owner Decisions 24–28 are approved as of 2026-12-12 and are recorded in §9.2. They approve the mortality-contribution policy, paired reversal/optional replacement transfer corrections, typed opening evidence, explicit historical-canonical selection, and managed projection edit restrictions. Existing Decisions 1–23 remain approved as of 2026-12-11. These approvals do not approve this remediation design or any schema/migration implementation.

Qualified poultry-domain/veterinary review remains pending for operational mortality-period and culling definitions, the meaning and admissibility of contribution sources, direct/estimated count methods, discrepancy interpretation/escalation, production-specific population categories, and any production formula or threshold. No universal poultry rule is asserted.

Engineering acceptance remains pending for contribution/current-pointer and aggregate-manifest integrity; exact correction authorization and completion markers; transfer-correction atomicity; IANA/tzdb and DST implementation; opening evidence validation; projection ownership; scoped canonical-row concurrency; idempotency and recursive-trigger/`REPLACE` coverage; migration rollback/populated-data preservation; and the separate nullable-mortality consumer cutover. Same-effective-time netting/precedence must be reviewed before any population calculation. This remediation design is not schema acceptance or production readiness.

### 14.9 Canonical proposed logical entity inventory

This inventory reconciles the proposed persistence names used in both H1.1 documents. It defines logical names only; no migration or physical schema has been created.

| Logical entity | Canonical proposed physical name | Purpose |
|---|---|---|
| Existing daily mortality aggregate current pointer | `daily_record_mortality_current` | Points by composite `(daily_record_id, revision_id)` to the accepted `daily_mortality_aggregate_revisions` revision for a managed daily row; owns no separate aggregate history and is updated by the managed write transaction. |
| Daily mortality contribution identity | `daily_mortality_contributions` | Stable independent report identity and source namespace/idempotency provenance. |
| Daily mortality contribution revisions | `daily_mortality_contribution_revisions` | Immutable quantity/source/actor/revision history for each contribution. |
| Daily mortality contribution current pointer | `daily_mortality_contribution_current` | Accepted current revision per contribution. |
| Aggregate mortality revisions | `daily_mortality_aggregate_revisions` | Immutable persistence mapping of `DailyRecordMortalityRevision`; stores accepted aggregate total/status, policy version, period/timezone, predecessor and payload manifest. |
| Aggregate membership/disposition | `daily_mortality_aggregate_memberships` | Exact contribution-revision membership and inclusion/exclusion/disposition in each aggregate. |
| Scoped canonical daily-record registry | `ledger_daily_record_keys` | One explicit managed selection per `(flock_id, farm-local reporting date)`; no global uniqueness on legacy `daily_records`. |
| Correction exact effects | `population_correction_effects` | Decision-bound exact target/result/effect rows for events, mortality revisions or transfer legs. |
| Correction completion marker | `population_correction_completion_markers` | Marks a complete, validated correction effect set; incomplete sets remain inert. |
| Opening-basis evidence | `population_opening_basis_sources` | Typed internal/ external evidence links and snapshots supporting `population_opening_bases`. |

Throughout this document and the persistence plan, these names are canonical. The migration `0003` implementation uses no claim of these logical remediation entities merely because existing 11-table names may overlap; implementation requires an accepted migration/schema revision.
