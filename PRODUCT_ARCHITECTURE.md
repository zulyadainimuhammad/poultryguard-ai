# PoultryGuard AI — Product Architecture

**Status:** Current implementation facts and target design are intentionally separated<br>
**Current repository baseline:** `206a979`<br>
**Related references:** [MASTER_PRODUCT_BLUEPRINT.md](MASTER_PRODUCT_BLUEPRINT.md), [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md), [ENGINEERING_STANDARDS.md](ENGINEERING_STANDARDS.md)

## 1. Architecture intent

Extend the working application incrementally. Keep a modular monolith and explicit application/data boundaries until measured requirements justify a different deployment boundary. The target architecture is a direction, not a claim that planned API, cloud, multi-user, production or sensor capabilities exist.

## 2. Existing verified architecture

At the repository baseline, the application is a local, single-process Streamlit product. Farm data persists in SQLite. Knowledge retrieval uses local embedding and FAISS components; answer generation calls Groq and requires network access and credentials.

| Layer / component | Existing implementation |
|---|---|
| Presentation | Streamlit application in `app/frontend/main.py`; shared premium visual tokens and reusable responsive helpers in `app/frontend/ui_components.py` |
| Application services | Farm, analytics, measurement observation/correction/quality-review/query, and answer-generation services in `app/services/` |
| Domain/data models | Python dataclasses in `app/database/models.py`, including farm/flock/daily record and immutable provenance/correction records |
| Persistence | SQLite connection setup in `app/database/connection.py`; parameterized repositories in `app/database/repositories.py` |
| Transactions | `UnitOfWork` coordinates repositories on one SQLite connection and write transaction |
| Schema evolution | Explicit migration runner, ledger, baseline recognition, checksums and additive SQLite migrations; migration operations are not implicitly run by Streamlit startup |
| Measurement provenance | Observation schema and services, correction request/decision history, quality-review events and query service exist. They do not constitute a complete end-user production workflow or analytics cutover |
| RAG | Markdown parsing/chunking, Sentence Transformer embeddings, FAISS index/retrieval, source metadata and Groq-backed answer generation |
| API / identity / tenancy | No production network API, authentication, multi-user authorization or farm-level tenant isolation is implemented |
| Production modules | Dedicated layer, broiler, breeder, inventory, health, sales, expenses, expert and sensor workflows are not implemented |
| Deployment | No production cloud service or provider is established by this architecture |

The existing runtime includes legacy `daily_records` and a separate provenance-aware observation foundation. Do not imply that all legacy rows have been backfilled, that observation capture is the sole source of truth, or that current analytics have cut over to observations. Preserve the existing working workflows while designing and testing any transition.

## 3. Target architecture

```mermaid
flowchart TB
  Clients[Responsive clients: current Streamlit; future client as justified]
  API[Versioned application/API boundary — proposed]
  Services[Application use cases]
  Domain[Farm, flock, production, inventory, finance, health domains]
  UOW[Repositories + Unit of Work]
  DB[(Relational database: SQLite local; PostgreSQL candidate for hosted multi-user)]
  RAG[RAG retrieval and answer orchestration]
  KB[Curated, versioned knowledge sources]
  Embed[Local/managed embedding runtime]
  Vector[(FAISS initially; replace only with measured need)]
  LLM[Configured answer-generation provider]
  Ingest[Validated import/sensor ingestion — proposed]
  Events[Append-only operational, population and measurement events]
  Audit[Audit, observability, backup and security controls]
  Clients --> API --> Services --> Domain
  Services --> UOW --> DB
  Domain --> Events
  Services --> RAG
  KB --> Embed --> Vector
  RAG --> Vector
  RAG --> LLM
  Ingest --> Services
  Ingest --> Events
  Audit -. governs .-> API
  Audit -. governs .-> DB
  Audit -. governs .-> RAG
```

The diagram is conceptual. It does not prescribe separate deployable microservices. Production adoption of an API, PostgreSQL, hosted vector search, object storage or a specific cloud is subject to workload, security, cost and operational evaluation.

## 4. Presentation layer

The current Streamlit UI remains the working presentation. Preserve the shared visual system, accessible labels, visible text alongside status colors, responsive layouts, clear empty/loading/error states and source display. Keep SQL, business rules and production formulas out of page code.

For future clients, add a versioned API only when multi-user, mobile, integration or hosted-operation requirements justify it. Compare evolving Streamlit with alternative clients against user evidence, accessibility, offline behavior, maintainability, delivery cost and identity needs. Do not select a replacement frontend by assumption.

### Synthetic presentation demonstration

The immediate conference demonstration must exercise the actual running application, not screenshots alone, and show only functionality verified as implemented. At this baseline that includes farm/flock registration, daily records and analytics; dedicated layer and broiler workflows remain planned. Use a dedicated synthetic dataset and isolated demonstration database or disposable test location; never seed, reset or overwrite farmer records or the real local database. The future demo harness must bind explicitly to its isolated data path and fail closed rather than fall back to the default local database. Provide safe, repeatable setup/reset instructions and label both synthetic values and planned features so neither is mistaken for actual farm results or implemented functionality. A live Knowledge Assistant segment is optional to the core demo and requires the current Groq network/credential dependency.

The later full Horizon 1 workflow demonstration retains the dedicated layer and broiler scenarios, reviewed production calculations, correction semantics, end-to-end testing and applicable H1 acceptance requirements. It is not a relabeling of the immediate conference demo, and neither gate alone implies all Horizon 1 scope is complete.

## 5. Application services and domain boundaries

Application services coordinate use cases, validate workflow rules, enforce authorization through an explicit identity/context boundary when introduced, and coordinate transactions through Unit of Work. Domain logic should be testable independently of Streamlit, storage and external providers.

Recommended logical modules within the modular monolith:

- **Farm and flock:** farm identity, membership, production cycle and operational context.
- **Population:** immutable placements, transfers, mortality, culling, sales, adjustments, counts and reconciliation.
- **Production:** specialized layer, broiler, breeder and dual-purpose records/calculations.
- **Health and biosecurity:** observations, vaccination, treatment, withdrawal and biosecurity events with professional workflow boundaries.
- **Inventory:** item, lot, receipt, issue, adjustment, expiry and balance.
- **Commerce and finance:** egg/bird sales, expenses, income and explicitly defined profitability views.
- **Measurements/environment:** observations, provenance, quality, correction and sensor ingestion.
- **Knowledge and intelligence:** retrieval, descriptive analytics, explainable rules, alerts and later model inference.
- **Expert support:** consented referral and attributed professional communication.

These are domain/module boundaries, not instructions to create one service or repository per bullet.

## 6. Repositories, Unit of Work and transaction rules

Repositories own persistence queries and map database rows to domain/application values. Services must not depend on SQL details. The current `UnitOfWork` opens one SQLite connection, creates repositories against that connection and commits or rolls back as a single transaction; write transactions begin with `BEGIN IMMEDIATE`.

Use the Unit of Work for invariants spanning reads and writes, including population-ledger events, production summaries with persisted events, inventory issue/receipt, sales posting and corrections. Validate within the transaction to prevent competing writers from passing checks against stale state. Make retries safe only where operations are explicitly idempotent. Do not expose mutable database connections to presentation code.

## 7. Database and migration strategy

### Existing

SQLite is the implemented local persistence. The repository has an explicit migration ledger/runner with baseline verification, checksums, transactional apply, validation and backup support. Existing schema migrations add provenance/correction structures; they do not automatically backfill or change analytics.

### Target

- Continue additive, versioned migrations and protect historical records.
- Never run production migrations implicitly at UI startup.
- For each migration, verify baseline, constraints, foreign keys, checksums, rollback behavior and preservation on disposable empty and populated copies.
- Provide an explicit, verified backup before applying production changes; test restore separately.
- Prefer append-only business events for population movements, measurement observations and audit history. Use corrections/supersession events rather than destructive updates where history matters.
- Investigate and reconcile existing duplicate daily records and cascading-delete behavior before adding uniqueness or changing retention semantics.
- Keep SQLite suitable for local/single-user operation. Evaluate PostgreSQL when concurrent hosted multi-user operation is a validated requirement. Test migration and parity; do not require a developer's local SQLite file for documentation, CI or builds.
- Do not select an ORM or migration framework unless it materially improves the repository's tested approach.

## 8. Production management architecture

### Shared production cycle

Represent a production cycle/flock with species, purpose, breed/strain where known, housing context, dates and explicit initial placement. Production-specific records reference the cycle and have precise event/observation times and units. Common identifiers and shared event infrastructure must not erase the distinct biology and workflows of production types.

### Layer workflow

Record egg collection as an event with collection time/period, count, source and relevant flock population context. Record grading separately by grade/category, count, defects/quality protocol and grading time. Reconcile graded, broken, rejected, retained, transferred and saleable eggs; grading must not create production and sales must not redefine eggs produced.

Support named, versioned metric definitions for:

- **Hen-day production:** egg count over a defined period divided by the defined live-hen exposure for that period; declare whether exposure uses daily live-hen counts or an approved equivalent.
- **Hen-housed production:** production relative to the starting hens housed/placed for that cycle, with cumulative/period convention explicitly named.
- **Egg mass:** egg count multiplied by measured or explicitly estimated average egg weight, in a declared period and unit.
- **Layer feed conversion:** feed quantity relative to egg mass for the same defined period, with unit conversions and missing-data rules stated.
- **Mortality and culling:** separate dead and deliberately culled birds; both affect live population, but must remain distinct causes/events.
- **Population history:** reconcile opening population plus placements/transfers in minus mortality, culling, sales and transfers out, with counted/observed balances and discrepancy events preserved.

These descriptions establish required semantics, not an approved universal formula. Select production-specific calculation conventions from authoritative poultry references and obtain qualified professional review before release. Retain calculation version and input provenance.

### Broiler workflow

Record placement date/count, source and batch; daily mortality and culls separately; dated representative weight samples with sample size, method, age and distribution where available; feed events/consumption; removals and market dispatch. Support:

- average daily gain from explicitly defined start/end average weights and elapsed days;
- feed conversion ratio with declared feed numerator and liveweight gain/output denominator, including the treatment of mortality, culls, feed wastage and partial periods;
- livability with a named start population, period and loss categories; and
- market performance from graded/actual weights, numbers, price, buyer and dispatch date.

No formula variant or target threshold is authoritative until backed by poultry-domain references and professional review. Never infer actual live birds solely from the initial count when movement or count data is incomplete.

### Breeder and dual-purpose workflows

Breeder workflows may require male/female population and ratio history, mating/egg collection, fertility, hatchability, set/hatch batches, chick output and parent-flock health/performance. Dual-purpose workflows must support the farm's documented egg and meat objectives, including separate output, population, sales and economic measures. Exact fields, definitions, workflows and reference formulas require producer discovery and specialist review before schema commitment.

## 9. Population movement ledger

The ledger is the authoritative explanation of population changes, not a periodically overwritten `current_count`. Each immutable movement records flock, effective date/time, movement kind, signed quantity or direction, source/destination flock where applicable, reason, recorder/source and any correction/reversal link. Event kinds include placement, transfer in/out, hatch/recruitment where relevant, mortality, culling, sale/removal, counted adjustment and reconciliation.

Expose separately:

1. initial/placed population;
2. calculated population from accepted movements;
3. directly observed live-bird count, with count time and method;
4. unresolved discrepancy between calculated and observed count; and
5. missing/incomplete movement coverage.

Do not silently reset history, treat an adjustment as a death, or substitute initial population for actual live population. Corrections append a reversal/correction with reason and actor. Reconciliation requires an authorized user and preserves both the calculated and observed values.

## 10. Measurement provenance

Keep a clear contract for metric, canonical unit, numeric value, reporting date, observation time, recording time, source type, actor/device/import reference, quality status, calibration/source reference, calculation method/version, correction relationship and notes. Distinguish the moment observed from the moment recorded. Unknown values stay unknown; missing reasons may be modeled explicitly without manufacturing historical provenance.

Existing observation/correction/review services and migrations provide a foundation. Before connecting them to production UI, legacy daily records or analytics, define dual-write/migration sequencing, accepted-value queries, correction authority, backfill policy and parity evidence. Preserve raw immutable observations and current legacy behavior until a separately reviewed cutover.

### User-facing correction workflow

Consequential production observations are not ordinary editable fields. A controlled end-user workflow must submit a correction against an exact observation, require a reason, record request/decision timestamps and actor identity when available, and preserve the original observation plus an immutable request, review decision and accepted supersession chain. Approval and quality-review transitions must follow the existing domain semantics; rejection must preserve the original and must not consume an accepted supersession link. Duplicate submissions must be idempotently recognized or explicitly rejected, and invalid requests must fail visibly. Concurrent/duplicate approvals must not create multiple accepted successors.

Farm profile details such as display name or contact information may use ordinary authorized updates with appropriate audit history; this does not authorize overwriting mortality, weights, egg counts, population movements or other consequential production observations. Analytics must exclude pending/rejected candidates and use the domain-approved accepted observation for each metric/version, tracing calculations to the selected source and correction chain. Until the UI and analytics integration is implemented and parity-tested, existing production behavior remains unchanged; the presence of correction services alone is not evidence of an end-user workflow.

## 11. Inventory and financial architecture

Inventory is a movement ledger: purchases/receipts, lot/batch, storage/location, quantity/unit, issue/use, transfer, return, spoilage/expiry and adjustment. On-hand quantity is derived by item/lot and movement history; never independently edit a balance without a traceable adjustment. Feed and medication issue/use can link to flock, treatment or production event but remain different concepts.

Sales are commercial transactions linked to a buyer/order, product, quantity, grade/weight, price, date, dispatch/settlement and return/credit events. Egg production, grading, egg inventory and sales are separate connected records. Bird sale/removal posts both commercial and population consequences atomically where the workflow requires it.

Expenses and income use documented categories, amounts, currency, dates, source documents and optional farm/flock/cost allocation. Profitability is a named calculation with explicit included/excluded costs, period, inventory valuation policy and allocation assumptions. Do not imply audited accounting or tax compliance without appropriate scope and review.

## 12. Authentication and authorisation

Not implemented in the current runtime. Before multi-user access, define identity lifecycle, MFA/credential recovery appropriate to risk, roles, farm memberships, invitations, expert roles, privileged operations, session security and audit events. Enforce authorization in application/API services and data access boundaries, not merely by hiding UI controls. Default deny; test that users cannot infer or access other farms' records through IDs, exports, search, AI context, cache or background jobs.

## 13. API architecture

No production API is implemented. If needed, introduce a versioned application boundary with typed request/response contracts, authentication/authorization, validation, stable error shapes, pagination, idempotency for retryable writes, rate limiting, audit context and contract tests. Keep API handlers thin and invoke the same application use cases as Streamlit. Do not create a separate deployment or microservice for each domain module.

## 14. Offline synchronization strategy

Offline capture and remote synchronization are separate capabilities. Neither is implemented by the current local Streamlit/SQLite application.

**Local offline capture (H1.6 target):** persist drafts and queued events durably on the device/local store, assign stable event identifiers, make local saves idempotent, retain client-recorded time and show local draft/pending/save-failed states. A local save is not a remote receipt or synchronization acknowledgement. Protect local data and define safe export, reset and device-loss handling.

**Remote synchronization (dependent on the proposed API and Horizon 2 identity/security work):** submit queued events through an authenticated API with an idempotency key and explicit server acknowledgement. The server assigns/returns its received timestamp; the client marks an event synchronized only after a valid acknowledgement. Define accepted/rejected/conflict outcomes, bounded retry/backoff and retryable versus terminal failures. Preserve client event time and event IDs across delays/retries. Resolve conflicts explicitly under authorized roles; immutable production events append and corrections supersede through reviewed workflows. Never silently use last-write-wins for production records.

H1.6 may define a provider-neutral sync contract and prepare local queue data for future synchronization, but it does not deliver remote synchronization. H2.2 must provide the API, authentication/authorization boundary, acknowledgement semantics and server-side idempotency before remote sync can be described as available. Test local persistence separately from remote duplicate, delayed and out-of-order delivery, authorization, acknowledgement loss/retry and conflict handling. The Groq-backed Knowledge Assistant requires network access for answer generation; do not claim it works offline.

Any future offline answer-generation mode requires a separately packaged and validated model/content path.

## 15. Localization architecture

English and Hausa are the initial localization priorities, subject to fluent user and poultry-domain review. Use translation catalogues for interface copy and validation messages; maintain reviewed regional poultry terminology and context rather than translating strings mechanically. Format units, dates and currency for the selected locale/region while preserving canonical stored values and calculation units. Test catalogue completeness, pluralization, fallback behavior, layout expansion, dates/numbers/currency and domain-reviewed terminology. Localized clinical or husbandry guidance requires qualified review; machine translation alone is not approval.

## 16. Sensor ingestion

No automated sensor ingestion or device registry exists. Future ingestion should use a device-agnostic validated contract, authenticated device identity, tenant/farm binding, sequence/event IDs, observed and received timestamps, units, calibration and quality metadata. Handle duplicates, late/out-of-order readings, clock drift, invalid values, device gaps, buffering and replay safely. Keep raw received payload access-controlled and retention-limited; never present unvalidated readings as reviewed measurements. Select hardware/protocol only after connectivity, calibration, maintainability, power, security and total cost research.

## 17. AI and machine-learning architecture

### Current AI functionality

The current Knowledge Assistant retrieves versioned Markdown chunks using local Sentence Transformer embeddings and FAISS, then sends a question and retrieved evidence to the Groq answer-generation API. Source metadata is displayed. The similarity score is a retrieval signal, not factual confidence. The system is not fully offline, not a predictive farm model and not veterinary diagnostic software.

### Proposed progression

1. **Descriptive analytics:** deterministic summaries from validated, traceable records.
2. **Explainable rules:** domain-reviewed conditions, evidence, threshold source/version and human acknowledgement.
3. **Anomaly detection:** evaluate data quality, seasonal/context effects and false alarms; human review before operational action.
4. **Forecasting/predictive models:** only after representative data and a defined decision are available; version and evaluate against suitable baselines and held-out/time-separated cohorts.

Every insight or prediction must expose its source records/features, method/rule/model version, generation time, uncertainty or interval where meaningful, missing-data limitations, evaluation scope and route for human review. Measure false-positive and false-negative behavior and subgroup/generalization limits. Retain professional escalation for health decisions. AI must never be represented as a substitute for veterinary diagnosis or treatment and must not prescribe medication/dosage absent professionally validated, authorized protocols.

## 18. Security, privacy and auditability

Plan for data minimization, purpose limitation, consented expert sharing, encryption in transit/at rest where supported, secrets management, least privilege, secure logging, retention/deletion policy, export, backup, incident response and threat modeling. Audit sensitive access, role changes, exports, correction/review decisions and consequential system operations without logging credentials or unnecessary personal/farm details. Assess external AI-provider data handling before transmitting personal, identifying or commercially sensitive context.

## 19. Pre-validation development cost policy

Before validated funding or revenue, prefer local development, open-source tools and provider-neutral interfaces. Do not make recurring paid services or expiring/pausable free tiers hard dependencies for development, deterministic tests or the core demonstration. Any paid recurring dependency requires an explicit architecture decision, cost assessment, approval and exit/migration plan. Keep deterministic local tests and core farm/production demonstration setup independent of external AI-provider availability. The existing Groq integration remains an online dependency for live answer generation; provider availability is not proof of offline support.

## 20. Architecture decision gates

Before cloud production: document workload, user, availability, recovery, region, connectivity, cost, privacy and support requirements; compare provider/topology; prove tenant isolation, migrations, backup restore, observability and deployment rollback. Before analytics cutover: prove metric parity and correction semantics on fixtures and representative, consented test data. Before sensor or ML investment: pass data-quality, field feasibility and professional-review gates. Record major choices and rejected alternatives as architecture decision records.
