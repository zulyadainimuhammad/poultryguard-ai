# PoultryGuard AI — Engineering Standards

**Status:** Mandatory engineering policy for future implementation<br>
**Applies to:** Application code, data, AI/ML, operations and documentation<br>
**Companion documents:** [MASTER_PRODUCT_BLUEPRINT.md](MASTER_PRODUCT_BLUEPRINT.md), [PRODUCT_ARCHITECTURE.md](PRODUCT_ARCHITECTURE.md), [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md)

## 1. Standards governance and reference frameworks

These standards set project requirements; they do not claim independent certification or legal/regulatory compliance. Use applicable editions and record the edition/version used in release evidence:

- **ISO/IEC 25010** — product quality model and quality requirements.
- **ISO 9241-210** — human-centred design activities across the lifecycle.
- **WCAG 2.2** — accessibility success criteria for applicable user interfaces.
- **OWASP Application Security Verification Standard (ASVS)** — security requirement and verification catalogue; select and document an appropriate version/level based on threat and data risk.

Use risk-based tailoring, explain deviations and obtain review for exceptions. A checklist or automated scan is not certification.

## 2. Python coding standards

- Support the Python version declared in `pyproject.toml`; at this baseline it is Python 3.11 (`>=3.11,<3.12`).
- Follow existing Python, Ruff lint/format and import conventions. Keep functions cohesive and types meaningful.
- Add type annotations to public service and domain boundaries; use dataclasses or existing patterns where they fit.
- Validate external/user input at service boundaries and protect domain invariants in the database where feasible.
- Raise actionable domain errors; do not hide failures with broad exception handlers, silent defaults or success-shaped fallbacks.
- Parameterize SQL. Never interpolate user-controlled values into SQL or unescaped HTML.
- Keep credentials, private data, generated local databases, indexes and model files out of source control.
- Avoid premature abstraction, duplicated logic and unrequested dependency additions.

## 3. Architecture and separation of concerns

- Preserve the modular-monolith approach unless measurable requirements and an approved decision record justify deployment separation.
- Presentation code renders and gathers input; application services coordinate use cases; domain logic defines invariants/calculations; repositories own persistence; Unit of Work coordinates atomic multi-repository operations.
- Keep SQL, production formulas, authorization decisions and AI-provider logic out of Streamlit page code.
- Inject repositories, providers and transaction boundaries to permit isolated tests.
- Keep external integrations behind explicit adapters/configuration. Network, provider, database and validation errors must be observable and appropriately actionable.
- Reuse existing services, repositories, Unit of Work, migration runner, provenance contracts and design-system helpers before adding parallel mechanisms.

## 4. Database migrations and historical records

- Make schema changes only through explicit, versioned migrations; do not mutate schema implicitly during application/UI startup.
- Migrations must be deterministic, transactionally safe where supported, checksum/version tracked, validated and tested for rerun behavior.
- Test migration on isolated empty and representative populated database copies, including rollback/failure injection, foreign keys, constraints and row/value preservation.
- Require verified backup and restore plan before production application. Never overwrite an existing backup silently.
- Prefer additive migration and explicit deprecation/cutover. No destructive migration, inferred historical observation timestamp, fabricated actor/source or silent backfill.
- Review duplicate records, deletion/cascade behavior and existing retention needs before adding unique constraints or changing foreign keys.
- Documentation generation, unit tests and CI must not depend on, open or modify a developer's local production-like SQLite database.

## 5. Data integrity and provenance

- Model business events as append-only where history matters; corrections create attributable, reasoned events or superseding observations rather than erasing source history.
- Use one Unit of Work transaction for related validation reads and writes where an invariant can be raced or partial persistence would be unsafe.
- Define identity, units, timezone, event/effective time, recording time, actor/source, quality state and correction linkage for consequential observations.
- Preserve `NULL`/unknown distinctly from numeric zero, not applicable, invalid, estimated or unobserved values.
- Keep calculated values traceable to input records, calculation method/version, time window and any exclusions.
- Audit sensitive record access, exports, permissions and review/correction actions without logging secrets or unnecessary personal information.

### User-facing record correction

- Separate ordinary profile edits (for example, farm contact/display details) from consequential production observations, population movements, egg counts, weights and other records that drive calculations.
- Never silently overwrite a consequential observation. Preserve the exact original and submit a correction request against its identifier with a required reason, request timestamp and actor identity when available.
- Follow approved correction-request and quality-review state transitions. Record the decision, decision timestamp, reviewer identity when available and immutable accepted supersession link; rejected requests leave the original intact and do not consume a supersession link.
- Make duplicate submission idempotent or explicitly reject it. Reject invalid requests with actionable feedback. Prevent duplicate/concurrent approvals from creating multiple accepted successors.
- Analytics use the domain-approved accepted observation for each metric/version; pending/rejected candidates are excluded. Retain traceability from calculation to selected observation and correction history.
- Test rejected, approved, duplicate and invalid requests; stale targets; quality-review transitions; actor/timestamp capture; immutable originals; concurrency; and calculation behavior.
- Authentication is not currently implemented in this local single-user runtime. Do not present an entered actor name as authenticated identity; capture a verified identity only when the authorization boundary exists.

## 6. Poultry production calculation verification

- Every production metric must have a written domain definition: purpose, species/production type, period, unit, numerator, denominator, population basis, exclusions, missing-data rules, rounding and formula version.
- Obtain authoritative poultry-domain references and qualified professional review for formulas, grades, thresholds, clinical workflows and interpretation before release.
- Create independently hand-checked fixtures and compare implementation results to an independent calculation or reviewed source examples.
- Cover chronological boundaries, partial periods, mortality, culling, transfer, missing inputs, zero values, duplicate records, corrections and changing population.
- Display metric definitions and period context to users; never imply that two differently defined variants are comparable.
- Separate observed counts from calculated balances. Never silently substitute initial flock population for actual live-bird population.
- Keep egg collection/production, grading/quality, egg inventory and sales as distinct connected records. Separate mortality from culling.
- Layer and broiler measures (including hen-day/hen-housed production, egg mass, FCR, ADG and livability) require individually approved conventions; do not hard-code universal targets based on an unreviewed source.

## 7. Measurement provenance

- Preserve original observation, source type, canonical unit, observation time, record/reporting date, recording time, actor/device/import reference and quality status where known.
- Distinguish observed time from recorded time; do not fabricate one from the other.
- Record sensor identity, location, calibration status/reference and ingestion/receipt time before treating sensor data as operationally reliable.
- Make missing, stale, estimated, rejected, corrected and pending-review states distinguishable.
- Record correction reason, target observation, decision actor/time and append-only review event. Rejected requests must not alter or consume a valid correction chain.
- Do not backfill historical provenance unless it is explicitly known from trustworthy evidence and the backfill is reviewed and labeled.
- Preserve legacy analytics behavior until a migration/cutover has parity tests and approval.

## 8. Automated testing

- Add focused tests for behavior changed or introduced, including failure paths and boundary conditions.
- Use temporary databases and synthetic fixtures for repository, migration and analytics tests; never point tests at a user's real farm database.
- Maintain a dedicated deterministic presentation dataset isolated from actual farmer records and the real local database. Setup and reset must target only the isolated demonstration location and be safe to repeat.
- Test Unit of Work commit, rollback, resource closure and concurrency-sensitive invariants.
- Test authorization across direct IDs, list/search, exports, cached state and AI context before multi-user release.
- Test RAG source attribution, no-evidence behavior, provider failures, safety regressions and prompt/untrusted-content boundaries.
- Test formula fixtures against independently reviewed expected values; do not merely restate implementation constants.
- Run existing test, Ruff lint/format and knowledge-content validation checks relevant to the change. Record unrun checks and reasons.
- Keep tests deterministic; external APIs, current time, random IDs and sensor feeds require stable fakes or controlled fixtures.

### End-to-end interface testing

- Cover complete user journeys for (1) farm registration, (2) flock registration, (3) production record entry, (4) saving and retrieving records, (5) production analytics and (6) Knowledge Assistant interaction.
- Evaluate Streamlit AppTest and browser-level automation against the actual application, its navigation and user-visible behavior before selecting a tool. Choose based on coverage, reliability, accessibility observability and maintenance cost; do not introduce a dependency unless the evaluation shows it is necessary.
- Exercise validation failures, recoverable errors, persistence across app reruns/restarts where applicable and safe presentation/demo data isolation.
- Check desktop and representative mobile widths, keyboard navigation/focus, zoom and relevant accessibility semantics. Combine automated coverage with manual visual and usability review; a unit test or screenshot alone is not end-to-end evidence.
- The presentation demonstration must launch the actual working application using synthetic scenarios and documented safe setup/reset instructions. Clearly identify planned features, and never represent synthetic results as real farm outcomes.

## 9. CI and code review

- CI must run supported Python checks, tests, lint/format, knowledge/reference validators and applicable security/dependency checks.
- Protect the default branch with required review and passing checks according to repository settings.
- Require review for schema, authorization, clinical content, production formula, AI/model and deployment changes from appropriately qualified maintainers.
- Pull requests explain user value, scope, data/migration impact, security/privacy impact, validation performed, rollout/rollback and documentation updates.
- Review for data loss, tenant boundaries, unsafe claims, silent failure, dependency risk and behavioral regressions—not only style.
- Do not merge failing required checks or suppress findings without an explicit, documented, time-bounded exception.

## 10. Security and privacy

- Use threat modeling proportionate to data sensitivity and exposed interfaces; map verification to a selected ASVS version/level.
- Apply least privilege, deny-by-default authorization, secure secret handling, parameterized queries, output encoding, input validation, dependency updates and safe error handling.
- Establish authentication, session, farm membership, expert authorization and audit controls before multi-user or hosted release. UI hiding is not authorization.
- Minimize collection and retention of personally identifiable, farm-commercial, health and expert-consultation data. Document purpose, access, export, retention/deletion and consent.
- Encrypt sensitive data in transit and at rest where supported; assess local/offline cache exposure and device-loss risks.
- Review external AI/provider terms, retention, region and data handling before sending user/farm data; send only minimum necessary context.
- Maintain vulnerability reporting, incident response, access revocation and backup/recovery procedures. Do not claim regulatory compliance absent qualified assessment.

## 11. UX, accessibility and responsive design

- Apply human-centred design: identify intended users and context, involve them throughout design, evaluate outcomes and iterate (ISO 9241-210).
- Target WCAG 2.2 AA for applicable web journeys as an engineering objective; verify rather than claim conformance.
- Provide semantic headings/labels, keyboard operation and visible focus, screen-reader status/error feedback, adequate contrast, text resizing/zoom and non-color status cues.
- Support narrow screens and practical touch targets; test tables/forms/charts at representative widths and zoom levels.
- Make units, periods, definitions, data coverage, source and uncertainty visible for production metrics and AI outputs.
- Preserve the existing shared design system and component helpers; avoid inaccessible custom HTML and unescaped content.
- Provide clear loading, empty, success, recoverable failure and destructive-action confirmation states. Do not make a failed save look successful.
- Validate localization with fluent users and domain reviewers; do not treat machine translation as approved clinical or husbandry guidance.
- English and Hausa are the initial localization priorities, subject to fluent user and poultry-domain review. Maintain translation catalogues and reviewed regional terminology; test locale-specific units, dates and currency formatting while preserving canonical stored values.
- Verify the six complete interface journeys defined in the end-to-end testing section and inspect desktop and representative mobile widths, keyboard navigation, validation, errors and persisted data.

## 12. Responsible AI

- Clearly distinguish retrieved source material, generated text, recorded farm facts, calculations, rules, model predictions and professional advice.
- Cite source documents and relevant sections where retrieval supports an answer; communicate when evidence is unavailable, stale or uncertain.
- Do not describe similarity as factual confidence or claim current answer generation is a predictive farm model.
- AI is not a replacement for veterinary diagnosis or treatment. Do not emit unsupported prescriptions/dosages; use professional escalation for consequential health decisions.
- Evaluate sensitive-topic outputs with qualified professionals and regression tests; monitor unsafe, misleading and unsupported results.
- Obtain consent and minimize data before including farm context in external provider prompts. Protect against prompt injection and untrusted retrieved content.
- Human review is required before consequential rules/alerts or health recommendations drive action. Preserve the evidence and version that produced an insight.

## 13. Machine-learning validation

No predictive model is considered ready solely because it runs or performs well on a training set.

- Assess provenance, missingness, label quality, representativeness, leakage, subgroup coverage, temporal drift and consent before model development.
- Define the intended decision, users, harm analysis, baseline and evaluation protocol before training.
- Use suitable held-out and preferably time-separated evaluation; report metric definitions, confidence/uncertainty, calibration where appropriate and limitations.
- Analyze false positives and false negatives by relevant cohorts and operational context; obtain domain review of acceptable tradeoffs.
- Version data lineage, features, code, model artifact, evaluation, thresholds and deployment; trace each prediction to the deployed version.
- Monitor drift, quality, user overrides and adverse outcomes; provide rollback/disable controls and human review.
- Move from descriptive analytics to explainable rules, then evaluated anomaly detection and only then validated forecasting when sufficient evidence exists.
- Do not claim clinical validity, causal impact, disease diagnosis or farm outcome improvement without appropriate independent evidence.

## 14. Documentation

- Keep current-state claims evidence-based and clearly separated from plans, hypotheses and design proposals.
- Update directly related product, architecture, API, schema, security, user and operational documentation with behavior changes.
- Document formulas, units, sources, assumptions, thresholds, data semantics, migration/rollback and known limits.
- Use architecture decision records for consequential technology, provider, schema, formula and data-policy choices.
- Avoid claiming standards certification, legal compliance, production readiness, offline capability or model validity without verification.
- Ensure developer instructions and examples never require access to a local database, secrets or production data.

## 15. Git branching, releases and change management

- Use focused branches and pull requests; do not commit secrets, user data, runtime databases or generated artifacts.
- Keep commits and changes scoped; review all generated files and migrations.
- Use reviewed release notes, versioning appropriate to project maturity, reproducible build/test evidence and an explicit rollback plan.
- Apply database migrations in a controlled release step with verified backup, operator approval, monitoring and restore procedure.
- Do not combine unrelated schema, UI, model and dependency changes without a clear dependency and review rationale.
- Tag or otherwise identify releases only after required checks and approvals pass; document known issues and support boundary.

## 16. Backup and recovery

- Define recovery point and recovery time objectives from product requirements before production launch.
- Encrypt and restrict backup access; establish retention, geographic/residency constraints and restoration ownership.
- Verify backup integrity and test restore to an isolated environment on a scheduled cadence and after material architecture changes.
- Preserve audit and migration compatibility across restore; monitor backup failure and age.
- Document incident triage, data-loss assessment, recovery steps, communication and post-incident review.
- A backup job without a successful restore exercise is not accepted as a proven recovery capability.

## 17. Release readiness and exceptions

Before a feature release, review the applicable standards above; production data integrity, security/privacy, accessibility, domain safety, automated tests, manual validation, documentation and rollback must have named evidence. Any exception records scope, rationale, risk owner, compensating controls, expiry/revisit date and approval. Exceptions cannot be used to claim certification or to waive a required professional review of poultry formulas, thresholds or clinical workflows.

## 18. Pre-validation development cost policy

- Before validated funding or revenue, prefer local development, open-source tools and provider-neutral interfaces.
- Avoid recurring paid services as hard dependencies for development, testing and core demonstration. Do not rely on free tiers that may expire, pause or require an upgrade as essential infrastructure.
- Before adding any paid recurring dependency, require an explicit architecture decision, cost assessment, approval and exit/migration plan.
- Keep deterministic local tests and core farm/production demonstration setup independent of external AI-provider availability. Tests must use deterministic local fixtures or controlled fakes where provider behavior is not the subject of the test; do not present fake AI responses as live generation.
- The current Groq-backed Knowledge Assistant remains an online dependency for live answer generation. Configure credentials locally, disclose network/provider requirements and never claim that this integration works offline.
