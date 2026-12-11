# PoultryGuard AI — Implementation Roadmap

**Status:** Product-wide staged roadmap; all long-term capabilities remain in scope<br>
**Baseline for current-state references:** `206a979`<br>
**Roadmap policy:** Work packages are gated by evidence and dependencies; priorities do not remove product capabilities.

## 1. Horizon map

| Horizon | Outcome | Priority |
|---|---|---|
| **Horizon 1 — PRESENTATION-READY PRODUCT** | Coherent, credible end-to-end production workflows on trustworthy data | Production-data foundations, layer management, broiler management, premium UX |
| **Horizon 2 — DEFENSIBLE COMMERCIAL BUSINESS** | Validated customer value and secure, supportable multi-farm operations | Farmer/professional validation, multi-user/cloud, health/biosecurity, inventory, sales and finance |
| **LONG-TERM EXPANSION — CONNECTED, PREDICTIVE AND SCALABLE POULTRY INTELLIGENCE** | Connected environments, broader production systems, explainable and validated prediction, expansion | Sensor integration, breeder/dual-purpose specialization, ML governance and international growth |

All packages require authoritative poultry-domain references and qualified professional review for production formulas, clinical workflows and thresholds before public use.

## 2. Work package delivery records

### Horizon 1 — PRESENTATION-READY PRODUCT

#### H1.1 — Production-data foundations and population history

- **Objective:** Provide a trustworthy shared foundation for flock lifecycle, current/derived population, movement history and measurement provenance.
- **Business value:** Prevents production summaries and later inventory/sales decisions from relying on ambiguous counts or overwritten values.
- **Functional requirements:** Capture placements, transfers, mortality, culls, sales/removals, observed counts and reasoned reconciliation; distinguish observed live count from calculated balance; support source, unit, time, correction and audit history; preserve existing daily-record workflows. Provide a controlled user-facing correction request and review path for consequential production observations; keep ordinary profile edits distinct.
- **Technical requirements:** Reuse repositories, Unit of Work and migration runner; use append-only movement/observation patterns; define accepted-value query semantics and transactional invariants; no silent initial-count fallback. Preserve the original observation, require correction reason, record request/decision timestamps and actor identity when available, and link accepted corrections through immutable supersession history. Follow existing correction-request and quality-review semantics; pending/rejected observations are not calculation inputs.
- **Dependencies:** Existing farm/flock/daily-record model, UoW, migrations and measurement services; domain agreement on movement types and correction roles.
- **Expected repository changes:** Focused changes under `app/database/`, `app/services/`, `app/frontend/`, `tests/`, migration versions and directly related architecture documentation; never require a developer's local database to build or test.
- **Database implications:** Additive, versioned schema only after duplicate/retention review; no destructive rewrite or automatic legacy backfill; preserve source rows and existing identifiers.
- **Risks:** Legacy duplicates, existing cascading deletes, correction ambiguity, count errors and dual-write divergence.
- **Automated tests:** Migration empty/populated-copy preservation, rollback and idempotency; event arithmetic; concurrency/transaction rollback; correction audit; missing-vs-zero and no-initial-count substitution. Test approved, rejected, duplicate and invalid correction requests, duplicate/concurrent approval, immutable originals, quality-review transitions and calculation selection of the appropriate accepted observation.
- **Manual validation:** Walk through placement, daily losses, transfer, cull, sale, observed count and reconciliation; verify history explains every balance. Correct an erroneous production record as a user; confirm request, review, rejection/approval, reason, timestamp, actor where available and resulting analytics are visible without overwriting the original.
- **Acceptance criteria:** Every displayed count is labeled as initial, calculated or observed; unresolved discrepancy is visible; no movement is silently discarded; historical data remains intact. Ordinary profile updates are separate from consequential record corrections. Only the domain-approved accepted observation contributes to calculations, with traceable lineage.
- **Completion evidence:** Reviewed domain contract, migration/backup rehearsal evidence, passing tests, reproducible demo workflow and signed product/domain review.

#### H1.2 — Layer production management

- **Objective:** Deliver a dedicated, end-to-end layer workflow and explainable layer performance.
- **Business value:** Supports frequent egg operations and gives layer farms meaningful production records beyond generic daily metrics.
- **Functional requirements:** Record egg collection by date/time/period; grade eggs separately by approved categories; reconcile collected, graded, broken/rejected, retained, saleable and transferred quantities; show hen-day and hen-housed production, egg mass, feed conversion, mortality/culling and population history with explicit periods and denominators.
- **Technical requirements:** Model collection, grading and production measures separately; link to flock and population exposure; version calculation definitions and persist/derive traceably; do not equate graded eggs or sales with eggs produced.
- **Dependencies:** H1.1 movement and measurement semantics; authoritative references and professional review of formula variants, grades and recording protocol.
- **Expected repository changes:** Layer domain/service/repository use cases, focused Streamlit screens/components, migration(s), fixtures, tests and metric documentation under existing patterns.
- **Database implications:** Additive layer-specific records and grading categories only after reviewed vocabulary; preserve append-only events and correction history.
- **Risks:** Inconsistent flock exposure denominators, changing grade definitions, missing collection windows and misleading comparisons.
- **Automated tests:** Collection/grading reconciliation; multiple records/period boundaries; missing and zero measures; each approved formula against hand-calculated reference fixtures; correction and population edge cases.
- **Manual validation:** Layer operator completes collection, grading, loss and period-summary workflow; poultry professional verifies terminology and displayed calculations.
- **Acceptance criteria:** Production, grade, inventory-ready and sold quantities remain distinct; each metric shows definition, unit, period, data coverage and source; no unreviewed thresholds or unsupported formula claims.
- **Completion evidence:** Approved metric specification and source list, reviewed reference calculations, tests, usability notes and a reproducible layer demo.

#### H1.3 — Broiler production management

- **Objective:** Deliver a dedicated broiler cycle workflow from placement through sampling and market dispatch.
- **Business value:** Enables farms to track growth and flock outcomes with the required mortality, weight, feed and market context.
- **Functional requirements:** Record placement batch/count, daily mortality and culling separately, weight samples with sample size/method/date/age, feed use, transfers/removals and market dispatch; calculate average daily gain, FCR, livability and market performance using approved definitions.
- **Technical requirements:** Associate every measure with cycle, time window, population basis and input provenance; represent sample context and do not treat a sample mean as a census; version formulas and preserve manual corrections.
- **Dependencies:** H1.1 population ledger; authoritative broiler references; professional approval of weight sampling and FCR/livability conventions.
- **Expected repository changes:** Broiler domain/application services, repositories and UI workflows, reviewed migrations, analytics fixtures/tests and user-facing metric help.
- **Database implications:** Additive placement, sampling, feed/output and dispatch records; retain event history and link sale/removal to the population ledger.
- **Risks:** Biased samples, inconsistent mortality/cull treatment, partial cycles and uncomparable feed/liveweight denominators.
- **Automated tests:** Sample size and chronology, ADG elapsed-time calculations, FCR fixtures under approved convention, population conservation, partial-cycle and missing-data behavior.
- **Manual validation:** Farm manager records placement, samples, mortality/culls and dispatch; expert reviews the calculations against an independent worksheet.
- **Acceptance criteria:** ADG/FCR/livability/market metrics declare protocol and denominator; source records are inspectable; placement is never presented as current live population; no universal thresholds are implied.
- **Completion evidence:** Domain-reviewed workflow and calculation specification, independent fixture review, passing automated tests and usability/demo record.

#### H1.4 — Premium UX and presentation readiness

- **Objective:** Bring priority farm, layer, broiler and Knowledge Assistant journeys into a consistent, accessible and confident product experience; support an immediate implemented-feature conference demo and the separate later full Horizon 1 workflow demonstration.
- **Business value:** Reduces avoidable entry errors and improves demonstration quality and user comprehension.
- **Functional requirements:** Clear onboarding and navigation; farm/flock context; responsive forms, charts and tables; meaningful empty/loading/error states; visible units, date periods, source and uncertainty; accessible keyboard and screen-reader labels; contextual help and safe AI boundaries. End-to-end interface coverage includes farm registration, flock registration, production record entry, saving/retrieving records, production analytics and Knowledge Assistant interaction.
- **Technical requirements:** Reuse current shared design tokens/components; keep business logic in services; escape user-controlled content; support narrow/mobile layouts, zoom and keyboard focus; avoid status conveyed by color alone. Evaluate Streamlit AppTest and browser-level automation against the actual application and workflows before selecting a tool; do not add dependencies unless the evaluation demonstrates a need.
- **Dependencies:** Existing design system and H1.1–H1.3 workflow contracts; research with intended farmers/managers and accessibility review.
- **Expected repository changes:** Targeted `app/frontend/` and `tests/` updates, design documentation and, if warranted, moderated usability scripts/results.
- **Database implications:** None expected; persist only explicitly required onboarding/preferences through reviewed migrations.
- **Risks:** Cosmetic changes masking workflow ambiguity, unsupported device assumptions, inaccessible custom HTML and scope expansion.
- **Automated tests:** End-to-end interface coverage for all six named journeys; validation/error and persistence checks; rendering-safe escaping; appropriate desktop and representative mobile viewport checks; automated keyboard/focus assertions where supported.
- **Manual validation:** Keyboard-only navigation; errors, validation and data persistence; visual review at desktop and representative mobile widths; conduct moderated task walkthroughs with representative users. Verify farm/flock/production records can be saved and retrieved and analytics reflect them.
- **Acceptance criteria:** Priority journeys can be completed without hidden requirements; meaning is not color-only; critical values and errors are understandable; issues are recorded and triaged. Both presentation milestones run the actual working application, not screenshots alone, and meet their distinct criteria below.
- **Completion evidence:** Reviewed designs, task-test findings, accessibility checklist, documented AppTest/browser-tool evaluation, passing test suite and a stable, reproducible demo path.

#### H1.5 — Knowledge Assistant and decision-support trust

- **Objective:** Maintain the current RAG workflow as a trustworthy, clearly bounded product capability and prepare explainable insight design.
- **Business value:** Makes poultry knowledge discoverable without confusing generated answers with professional advice or validated farm prediction.
- **Functional requirements:** Show sources and answer limitations; identify stale/missing retrieval; provide safe escalation for health/treatment questions; define future descriptive insight and explainable-rule contracts, without representing planned rules as implemented.
- **Technical requirements:** Version corpus/index/model/provider configuration; curate evaluation questions and expected sources; test prompt-injection/untrusted-document boundaries and provider errors; separate answer text, retrieved evidence and farm facts.
- **Dependencies:** Knowledge-source provenance and domain/veterinary review; Groq provider configuration and privacy review.
- **Expected repository changes:** Focused RAG/service tests, knowledge-base evaluation fixtures and documentation; no external provider secrets in code.
- **Database implications:** None for current RAG; future insight/audit stores require explicit design.
- **Risks:** Hallucination, unsupported clinical guidance, source drift, API outage and third-party data exposure.
- **Automated tests:** Retrieval/source association, no-evidence behavior, provider error paths, safety regressions and versioned evaluation.
- **Manual validation:** Professional review of high-risk answer sets; inspect citations, uncertainty, referral language and user understanding.
- **Acceptance criteria:** UI does not claim full offline operation, predictive capability or diagnosis; source and uncertainty boundaries remain clear; provider failures are explicit.
- **Completion evidence:** Evaluation report, professional review log, regression tests and documented provider/data boundary.

#### H1.6 — Offline-ready record capture and initial localization (new work package)

- **Objective:** Deliver a field-validated foundation for offline production record entry and initial English/Hausa localization without implying offline AI availability.
- **Business value:** Supports farm work under intermittent connectivity and makes core workflows understandable in the initial language contexts.
- **Functional requirements:** Save local drafts and queue records durably across restart; show local draft, pending and local-save-failed states; support safe retry of local persistence; provide reviewed English and Hausa interface catalogues, regional poultry terminology and locale-aware units/date/currency presentation.
- **Technical requirements:** Assign stable event IDs and make local persistence idempotent; preserve client-recorded time. Do not mark an event synchronized without a server acknowledgement or fabricate a server-received timestamp. Protect sensitive local data against device loss and preserve canonical stored quantities/timestamps. Define the remote sync contract, but do not implement or claim remote synchronization in H1.6. No silent last-write-wins for production records. The Groq-backed Knowledge Assistant remains online-only for live answer generation.
- **Dependencies:** H1.1 provenance and correction semantics; local persistence boundary; field connectivity research; fluent English/Hausa users and poultry-domain reviewers. Remote synchronization is explicitly deferred to the authenticated/versioned API and authorization work in H2.2.
- **Expected repository changes:** Local draft/queue and sync-state workflows, focused persistence and sync tests, translation catalogues, locale formatting helpers and reviewed documentation; implementation stack selected only after architecture evaluation.
- **Database implications:** H1.6 may require additive local draft/queue state, stable event identity and client-recorded time; server-received time, acknowledgement and authorization outcomes belong to the future API/server schema in H2.2. Define retention, encryption and reset semantics before implementation.
- **Risks:** Device loss, duplicate submission, clock skew, reordered records, unsafe conflict resolution, untranslated/mistranslated domain language and expanding scope into unsupported offline AI.
- **Automated tests:** Local persistence idempotency, stable event IDs, queue durability across restart, local save failure/retry, and locale/catalogue completeness and formatting. Remote duplicate, delayed/out-of-order synchronization, acknowledgement loss, authorization and conflict tests are required with H2.2 API delivery, not counted as H1.6 implementation evidence.
- **Manual validation:** Simulate local offline capture, restart, local persistence failure/retry and device-loss recovery on representative devices; fluent reviewers validate English/Hausa terminology, units and presentation. Remote reconnect/conflict validation is gated on H2.2.
- **Acceptance criteria:** Local drafts/queues survive restart and repeated local submission does not duplicate a record; local pending/failed states are distinguishable. H1.6 does not claim remote sync or server acknowledgement. No production record is silently overwritten; local data protection and recovery risks are documented; English/Hausa content is reviewed; no offline AI claim is made.
- **Completion evidence:** Local capture design, automated tests, field connectivity/usability findings, fluent/domain review and documented local-data/device-loss procedure. Remote sync evidence is separately required under H2.2.

### Horizon 2 — DEFENSIBLE COMMERCIAL BUSINESS

#### H2.1 — Customer discovery, field validation and localization

- **Objective:** Determine who benefits, under what farm conditions, and whether workflows are usable and worth paying for.
- **Business value:** Reduces risk of building an expensive product without adoption or a sustainable support model.
- **Functional requirements:** Structured farmer/manager and expert discovery; consented pilot; usability, record-quality and repeated-use measures; continue English/Hausa review of regional terminology and operational assumptions.
- **Technical requirements:** Minimize research data, separate synthetic/demo data from participant data, define metrics before collection and secure any pilot environment. Review localization catalogues, units/date/currency formats and connectivity findings with fluent users and poultry-domain reviewers.
- **Dependencies:** H1 demonstrable workflows, ethics/privacy review and participant recruitment.
- **Expected repository changes:** Research protocols/results in approved documentation, prioritized product issues and focused usability/evaluation tests.
- **Database implications:** Pilot data requires explicit consent, access, retention, export and deletion plan; no production dataset in test fixtures.
- **Risks:** Sampling bias, participant privacy, overclaiming causality and confusing usability feedback with clinical validation.
- **Automated tests:** Consent/access workflow tests where implemented; data retention/export checks; evaluation pipeline reproducibility.
- **Manual validation:** Moderated sessions across farm contexts and connectivity; qualified poultry/veterinary/extension reviews.
- **Acceptance criteria:** Findings include participant/context limits, validated and rejected assumptions, prioritized changes, no unsupported impact claims.
- **Completion evidence:** Approved study protocol, anonymized findings, professional review evidence and product decision record.

#### H2.2 — Multi-user, multi-farm security and cloud foundation

- **Objective:** Support remote shared operation with enforceable identity, authorization, tenant isolation and reliable operations.
- **Business value:** Enables commercial access across farms and organizations with defensible data protection.
- **Functional requirements:** Authentication, farm invitations/membership, least-privilege roles, expert access, audit, account recovery and secure export; service availability, restore and incident processes. Establish authenticated remote synchronization for H1.6 local queues with explicit accepted/rejected/conflict acknowledgement.
- **Technical requirements:** Define versioned API boundary and threat model; compare PostgreSQL/cloud options against requirements; add secrets management, encryption, CI/CD, observability, backups and rollback. Implement server-side authorization, event-ID/idempotency handling, server-received timestamps, acknowledgement semantics, retryable/terminal error contracts and explicit conflict resolution; never apply silent last-write-wins to production events.
- **Dependencies:** Customer/operational requirements, H2.1 evidence, authorization model and migration plan, plus H1.6 local queue/event contract. Remote sync is not an H1.6 prerequisite or claim; this package supplies the server/API/security dependency.
- **Expected repository changes:** API/auth modules only as justified, deployment/CI configuration, environment documentation, security tests and migration tooling.
- **Database implications:** Tenant-aware schema/indexes, access constraints, migration/rehearsal and tested backup/restore; preserve farm histories.
- **Risks:** Cross-tenant data leakage, cloud cost, operational complexity, outages, account compromise and untested restores.
- **Automated tests:** Authorization matrix and IDOR isolation; API contracts; duplicate/idempotent, delayed and out-of-order sync; acknowledgement loss/retry; conflict handling; migration parity; secret scanning; dependency/security checks; backup restore smoke tests.
- **Manual validation:** Threat-model review, external security assessment appropriate to launch risk, restore/incident drills and operational readiness.
- **Acceptance criteria:** Deny-by-default access verified across UI/API/search/exports/AI; remote sync requires authenticated server acknowledgement and is retry-safe; conflicts are visible/resolved explicitly with no silent production overwrite; backup restore meets approved objectives; deployment and rollback are repeatable.
- **Completion evidence:** Architecture decisions, threat model, security review, successful restore/drill logs, monitored staging and launch approval.

#### H2.3 — Health, biosecurity, feed and medication inventory

- **Objective:** Connect health and biosecurity records to traceable inventory and professional review.
- **Business value:** Reduces fragmented operational records and supports safer, more accountable stock/use workflows.
- **Functional requirements:** Health observations, vaccination/treatment records, biosecurity checks, tasks, medication/feed receipts and lots, issues/use, expiry/withdrawal tracking where required; professional escalation; no AI diagnosis or unreviewed dosage.
- **Technical requirements:** Role-gated clinical records; append-only treatment/stock events; units, lot, source, actor and flock linkage; expert-approved vocabulary/workflows.
- **Dependencies:** H2.2 authorization/tenant boundary, specialist review, inventory accounting and local regulatory review.
- **Expected repository changes:** Health/biosecurity/inventory modules, forms, migrations, domain references and safety tests.
- **Database implications:** Additive event and lot tables, retention/audit policy, restricted deletion and atomic stock issue/use.
- **Risks:** Unsafe clinical interpretation, unverified products/doses, expiry errors and inventory balance drift.
- **Automated tests:** Stock conservation, expiry/withdrawal controls, authorization, audit immutability and safe AI/referral boundaries.
- **Manual validation:** Veterinary/agricultural professionals review clinical workflow and terminology; farm staff simulate receiving, issuing and reconciliation.
- **Acceptance criteria:** Product does not diagnose/prescribe; stock is ledger-derived and reconciled; clinical data access and attribution are auditable.
- **Completion evidence:** Professional/regulatory review, test evidence, user walkthrough and documented unresolved clinical limits.

#### H2.4 — Egg/bird commerce, expenses and profitability

- **Objective:** Connect production to sale, expense and farm-level financial visibility.
- **Business value:** Helps operators understand stock movement and business performance, supporting a validated commercial proposition.
- **Functional requirements:** Orders, buyers, graded egg/bird products, dispatch, returns, receipts/settlement, expenses, income and transparent period profitability.
- **Technical requirements:** Separate production, grading, inventory, sales and financial ledgers; atomic sale/removal consequences; explicit currency, units, allocation and valuation policy.
- **Dependencies:** H1 layer/broiler records, H1.1 population ledger, H2.3 inventory, market research and accounting-domain review.
- **Expected repository changes:** Sales/finance services, repositories, workflow UI, migration(s), calculation documentation and tests.
- **Database implications:** Append-only transaction records, linked reversals/returns, currencies and source evidence; no destructive balance edits.
- **Risks:** Inventory/sales mismatch, ambiguous revenue recognition, incorrect cost allocation and implying audited accounts.
- **Automated tests:** Stock reconciliation, return/reversal, arithmetic and rounding, period/currency handling, allocation boundaries and population transfer.
- **Manual validation:** Farm owner reconciles sample transactions to source records; accounting professional reviews profitability definitions.
- **Acceptance criteria:** Egg production/grading/on-hand/sold remain separate; bird sale updates population and sale records consistently; profit definition and assumptions are visible.
- **Completion evidence:** Reconciliation examples, independent calculation review, passing tests and user validation.

#### H2.5 — Commercial operations, expert support and customer success

- **Objective:** Establish repeatable onboarding, support, consent-based professional escalation and validated business model operations.
- **Business value:** Turns a useful pilot into a trusted, maintainable service rather than a software-only release.
- **Functional requirements:** Customer onboarding, support/escalation, verified expert directory, farmer-initiated case, scoped consent, attributed response and follow-up; evaluate subscription/organization plans without fixing price prematurely.
- **Technical requirements:** Case access controls, consent version/history, notification reliability, audit and support tooling with minimization; define billing integration only after pricing validation.
- **Dependencies:** H2.1 pilot, H2.2 identity/operations, H2.3 safety workflows and expert verification process.
- **Expected repository changes:** Expert-support and onboarding components, support/runbook docs, consent/access tests and validated commercial decisions.
- **Database implications:** Case, consent, professional verification and communication history with retention and access constraints.
- **Risks:** Unqualified advice, delayed emergency response, consent scope creep, support burden and weak unit economics.
- **Automated tests:** Consent revocation/scope enforcement, unauthorized case access, audit and notification retry/deduplication.
- **Manual validation:** Professional and farmer walkthrough, escalation tabletop exercise, support simulation and commercial interviews.
- **Acceptance criteria:** Expert credentials/role verified; farmer controls shared records; AI/professional content clearly distinct; service limitations and response expectations explicit.
- **Completion evidence:** Verified workflow, expert review, support playbook, privacy assessment and recorded pricing/business-model findings.

### LONG-TERM EXPANSION — CONNECTED, PREDICTIVE AND SCALABLE POULTRY INTELLIGENCE

#### L1 — Environmental sensors and connected monitoring

- **Objective:** Add dependable sensor information after manual workflows and data contracts are proven.
- **Business value:** Enables timely environmental coverage and richer operational context.
- **Functional requirements:** Device registration, calibration, location, time series, gaps, quality flags, status and manual-vs-device comparison.
- **Technical requirements:** Authenticated device ingestion, idempotent events, buffering/replay, clock handling, telemetry validation, secure device lifecycle and provider-neutral contract.
- **Dependencies:** H1.1 provenance, H2.2 hosted security/operations, farm connectivity/device research and qualified threshold review.
- **Expected repository changes:** Ingestion adapters, device/telemetry services, monitoring views, migrations and integration test harness.
- **Database implications:** Time-series growth/retention strategy; raw payload policy; indexed observations and calibration history.
- **Risks:** Poor calibration/placement, connectivity gaps, unsafe alerts and hardware support burden.
- **Automated tests:** Duplicate/out-of-order/replay, clock skew, invalid units, revoked device, load and data-gap tests.
- **Manual validation:** Field calibration and connectivity trials across representative houses/seasons; professional review of warning rules.
- **Acceptance criteria:** Readings trace to device and calibration state; missing/stale readings are visible; no universal warning threshold is asserted without review.
- **Completion evidence:** Field trial report, device security assessment, validated ingestion tests and approved operations plan.

#### L2 — Breeder and dual-purpose production

- **Objective:** Deliver specialized records and analytics for reproduction/hatchery and mixed egg/meat objectives.
- **Business value:** Completes important long-term production scope and serves farms whose workflows do not match standard layer/broiler models.
- **Functional requirements:** Specialist-reviewed breeder population/sex, mating, eggs, fertility, hatchability, hatch/chick and parent flock workflows; dual-purpose goals and separately traceable egg/meat outputs.
- **Technical requirements:** Domain extensions reuse shared population, inventory, measurement and sales patterns while preserving production-specific semantics.
- **Dependencies:** H1 production foundation, H2 commercial modules, producer interviews and specialist domain references.
- **Expected repository changes:** Breeder and dual-purpose modules/UI, migrations, metric definitions, examples and dedicated tests.
- **Database implications:** Production-specific event tables and formula versions; maintain compatibility with shared flock lifecycle.
- **Risks:** Regional variation, biologically invalid aggregation and unsupported hatchery assumptions.
- **Automated tests:** Workflow invariants, calculation fixtures, population reconciliation and variant-specific missing-data handling.
- **Manual validation:** Breeder/hatchery and dual-purpose professional/farmer review of terminology, formulas and complete workflows.
- **Acceptance criteria:** Specialized outputs are not forced into layer/broiler calculations; definitions and scope are explicit and reviewed.
- **Completion evidence:** Approved domain specifications, independent reference examples, field usability and test report.

#### L3 — Explainable anomaly detection and validated forecasting

- **Objective:** Progress from descriptive analytics to evaluated anomaly detection and forecasting only when evidence permits.
- **Business value:** May provide earlier, more useful decision support without substituting opaque predictions for farm judgement.
- **Functional requirements:** Explainable evidence-linked insights; prediction period, uncertainty, limitations, human review, feedback and escalation.
- **Technical requirements:** Data-quality audit, leakage controls, cohort/time-split evaluation, baseline comparison, model/rule registry, versioning, drift monitoring and rollback.
- **Dependencies:** H1–H2 quality data, representative consented longitudinal dataset, expert-defined target use and review governance.
- **Expected repository changes:** Evaluation datasets/pipelines, model metadata/inference boundaries, monitoring and explainability interfaces; model artifacts separately governed.
- **Database implications:** Versioned insight/prediction provenance, inputs/features references and review/feedback events with retention controls.
- **Risks:** Biased or sparse data, false alarms/missed risks, distribution shift, causal overclaim and automation bias.
- **Automated tests:** Reproducible metrics, calibration/uncertainty, false-positive/negative analysis, drift, subgroup and safety regression suites.
- **Manual validation:** Independent domain review, prospective or otherwise appropriate field evaluation and human-factors review before operational action.
- **Acceptance criteria:** Model improves on a predeclared baseline for its intended context; uncertainty and failure modes are reported; human review and rollback are operational.
- **Completion evidence:** Versioned evaluation report, domain approval, monitored pilot results and explicit authorization for the bounded use case.

#### L4 — International and scalable platform expansion

- **Objective:** Adapt product, operations and governance for additional regions, languages, partners and growth.
- **Business value:** Extends validated product value beyond the initial context without weakening localization or reliability.
- **Functional requirements:** Region/language configuration, local units/currency/terminology, data export and region-specific expert/knowledge support.
- **Technical requirements:** Capacity and tenancy testing, localization framework, data-residency review, resilient operations and provider portability only where justified.
- **Dependencies:** H2 commercial validation, H2.2 security/operations, L1/L2 domain maturity and target-market research.
- **Expected repository changes:** Localization catalogs, regional configurations, capacity/integration tests, deployment and support documentation.
- **Database implications:** Locale-aware presentation without changing canonical event values; region/data-residency requirements and migration impact assessed.
- **Risks:** Mislocalized clinical guidance, fragmented support, legal/privacy differences and premature scaling cost.
- **Automated tests:** Locale formatting, translation completeness, tenancy/capacity and region-specific policy gates.
- **Manual validation:** Fluent/local poultry-professional review, target-market customer discovery and operational readiness exercise.
- **Acceptance criteria:** Each target market has validated user need, reviewed content, support plan, privacy/security assessment and measurable operating case.
- **Completion evidence:** Market decision record, localized usability results, capacity/security reports and approved launch readiness.

## 3. Cross-horizon gates

- Production formulas, thresholds and clinical workflows cite authoritative poultry-domain references and receive qualified professional review.
- Population-derived values state their source and never silently fall back to initial population.
- Migrations preserve historical records and are tested on isolated copies with backups and rollback evidence.
- AI/ML work reports data quality, evaluation, uncertainty, version, traceability, human review and false-positive/false-negative analysis.
- User-facing release requires appropriate accessibility, privacy, security and manual task validation.
- Completion evidence is linked to the work package; a passing unit test alone does not establish field readiness or product impact.

## 4. Horizon 1 presentation demonstrations

These are two distinct gates within Horizon 1. The immediate conference demonstration is limited to verified functionality already present at the repository baseline. The later full Horizon 1 workflow demonstration includes the planned layer and broiler product capabilities. Neither gate alone declares all Horizon 1 work complete.

### Immediate conference demonstration — implemented functionality only

- **Minimum demonstrable user journeys:** In the actual running application, register/select a farm, register/select a flock, enter daily records, save and retrieve records, and review the current flock analytics. The Knowledge Assistant may be shown only as a live online capability when Groq is configured and reachable.
- **Verified functionality:** Restrict claims to the current farm profile, flock management, daily-record and flock-analytics workflows, plus the RAG assistant's actual online behavior. Dedicated layer and broiler workflows and their specialized metrics are planned, not implemented; do not simulate them as completed product functions.
- **Synthetic demo data:** Use a dedicated deterministic synthetic dataset and isolated demonstration database/disposable location; never use or reset farmer records or the real local database. The future demo harness must bind to its explicit isolated path and fail closed instead of using the default local database. Label the data and every result synthetic; make no real production or impact claims.
- **Startup and provider boundary:** Document tested Python/dependency setup, startup command (`streamlit run app/frontend/main.py`), synthetic setup/seed/reset commands and configuration. Core farm/record/analytics setup and deterministic checks must not depend on external AI availability. Live Groq generation requires network access and a locally configured credential; never embed secrets or imply offline operation. If unavailable, disclose that live AI was not demonstrated rather than presenting a mock response as live.
- **Visual and safety review:** Smoke-test application startup and every shown workflow; review desktop and representative mobile widths, keyboard interaction, validation/errors, labels, data persistence and visible implemented/planned boundaries.
- **Acceptance criteria:** The actual app launches from documented instructions; only implemented, verified behavior is presented as implemented; synthetic data is isolated and safely repeatable; smoke tests pass; layer and broiler capabilities are explicitly marked planned; limitations and the optional online AI dependency are clear.
- **Completion evidence:** Isolated synthetic fixture and reset procedure, tested launch instructions, application smoke-test results and a presentation capability/limitation brief.

### Full Horizon 1 workflow demonstration — later delivery gate

- **Minimum demonstrable user journeys:** Include farm and flock setup, production record entry/retrieval, analytics, layer egg collection/grading and broiler placement/weight/mortality/market workflows, plus the six complete UX journeys specified in H1.4. Clearly mark any capability still planned.
- **Verified functionality:** Layer and broiler flows must be implemented in the running application. Their displayed production calculations must use authoritative references, qualified review and independently checked fixtures. The user-facing correction workflow must preserve originals and demonstrate approved/rejected review semantics. H1.6 local offline capture must be demonstrated as local-only; remote sync remains H2.2-dependent.
- **Synthetic demo data:** Use deterministic isolated farm/layer/broiler scenarios with a safe repeatable reset, separate from actual farmer records and the real local database. Never present synthetic values as field outcomes.
- **Startup and provider boundary:** Provide full launch prerequisites, tested setup/start/seed/reset instructions and required configuration. Core product flows and deterministic tests remain independent of live external AI-provider availability. A live Groq segment requires network/credential; if unavailable disclose it and do not substitute a fake answer.
- **Review and known limitations:** Run application smoke and end-to-end tests, core calculation tests, visual review, desktop/mobile and keyboard checks; disclose remaining Horizon 1 work, remote-sync dependency, planned capabilities and current AI boundary.
- **Acceptance criteria:** The running application demonstrates implemented layer and broiler workflows; reviewed calculations and required end-to-end journeys pass; local offline capture is not mislabeled as remote synchronization; setup/reset is isolated and repeatable; synthetic data is clearly labeled; no uncompleted feature or real-world outcome is misrepresented.
- **Completion evidence:** Versioned demo fixtures and instructions, smoke/E2E/calculation test reports, review notes, reproducible launch evidence and capability/limitation briefing. Passing this gate is not proof every Horizon 1 work package is complete.

## 5. Sequencing and scope control

Before validated funding or revenue, prefer local development, open-source tools and provider-neutral interfaces; avoid recurring paid services or unstable free tiers as hard dependencies for development, tests and core demo setup. Any paid recurring dependency needs an architecture decision, cost assessment, approval and exit/migration plan. Keep deterministic local tests and core demonstrations independent of external AI-provider availability; live Groq generation remains an optional online dependency, not an offline capability.

Within Horizon 1, complete the smallest safe shared data foundation needed to support layer and broiler workflows, then deliver those workflows, local offline-capture/localization foundation and premium UX in integrated increments. The immediate conference demo is limited to verified existing functionality; the fuller H1 demonstration requires layer and broiler workflows and their reviewed calculations. Neither demonstration replaces completion of H1.1–H1.6. Remote synchronization depends on the authenticated/versioned API and authorization work in H2.2. Horizon 2 cloud, security and commercial work may be designed earlier, but production launch requires its listed dependencies. Long-term sensor and ML packages are gated by validated data and field evidence. All sixteen capabilities in the Master Product Blueprint remain represented by this roadmap; the original fourteen work packages remain, with H1.6 clearly identified as an addition.
