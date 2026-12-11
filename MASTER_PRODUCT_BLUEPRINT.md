# PoultryGuard AI — Master Product Blueprint

**Status:** Permanent product direction; implementation status is stated separately<br>
**Repository baseline for current-state statements:** `206a979`<br>
**Initial market context:** Northern Nigeria, with broader sub-Saharan African needs considered<br>
**Companion documents:** [PRODUCT_ARCHITECTURE.md](PRODUCT_ARCHITECTURE.md), [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md), [ENGINEERING_STANDARDS.md](ENGINEERING_STANDARDS.md)

## 1. Product vision

PoultryGuard AI is an integrated AI-powered poultry farm management, production intelligence and decision-support platform. It will connect reliable farm records, production workflows, inventory, sales, costs, environmental observations, curated poultry knowledge and qualified expert support so people responsible for poultry operations can make more informed, timely and traceable decisions.

The long-term scope is deliberately broad and is not reduced to a knowledge chatbot or a single production type. It includes:

1. Farm and flock management.
2. Layer production management.
3. Broiler production management.
4. Breeder and dual-purpose management.
5. Poultry health and biosecurity.
6. Feed and medication inventory.
7. Egg and bird sales.
8. Farm expenses and profitability.
9. Environmental and sensor intelligence.
10. Farm analytics and reporting.
11. AI Knowledge Assistant.
12. Explainable AI insights and alerts.
13. Machine learning and predictive intelligence.
14. Veterinary and agricultural expert support.
15. Multi-user and multi-farm management.
16. Cloud infrastructure and international expansion.

Capabilities will be delivered in evidence-led increments. Horizon sequencing determines investment and readiness; it does not remove any item from the product vision.

## 2. Mission and objectives

### Mission

Help poultry farmers and their trusted advisers maintain better operational records, understand production performance and act on relevant evidence while keeping professional judgement, user agency and data integrity central.

### Product objectives

- Make routine farm and flock records easy to enter, review and retain.
- Turn recorded events into transparent production measures with visible definitions, units, periods and denominators.
- Support layer, broiler, breeder and dual-purpose workflows without forcing them into one generic production model.
- Connect biological production records to stock movements, inventory, sales and costs without conflating them.
- Make AI-generated content distinguishable from measured facts, calculated metrics and professional advice.
- Support intermittent connectivity and practical farm conditions through an explicit offline and synchronisation design.
- Earn commercial trust through useful workflows, privacy, reliability, professional review and demonstrated user value.
- Expand across farms, users, regions, languages and infrastructure only when operational and market evidence supports it.

## 3. Problem definition

Poultry operations often manage production information across paper records, memory, spreadsheets, messaging tools and disconnected applications. This makes it difficult to:

- reconstruct population changes and explain differences between expected and observed birds;
- compare feed, mortality, growth, egg production, quality and financial outcomes over consistent periods;
- keep stock on hand, purchases, use, sales and costs in agreement;
- distinguish missing measurements from actual zero values or from later corrections;
- detect changes early without confusing an unusual reading with a diagnosis;
- retrieve trustworthy poultry guidance in a relevant language and local context; and
- share sufficient, consented context with a qualified veterinary or agricultural professional.

The product hypothesis is that connected, well-defined records and workflows can reduce avoidable administrative friction and improve the quality of operational decisions. No productivity gain, mortality reduction, diagnosis accuracy or commercial impact is claimed until measured in appropriately designed field evaluation.

## 4. Target customers and users

### Initial customer hypotheses

- Smallholder and emerging commercial poultry farms.
- Layer, broiler, breeder and dual-purpose farm operators.
- Farm owners and managers coordinating one or multiple sites.
- Poultry cooperatives, integrators and agricultural programmes that support multiple farms.
- Veterinary professionals, agricultural extension workers and poultry advisers.

These are customer hypotheses, not confirmed market segments or validated willingness-to-pay findings.

### User roles

| User | Core need | Product boundary |
|---|---|---|
| Farmer / owner-operator | Record daily activity, understand flock status, track stock, sales and costs, ask poultry questions | Controls own farm data and decides whether to seek professional help |
| Farm manager / worker | Complete assigned routines accurately and see relevant farm/flock context | Access should be role- and farm-scoped; no implicit access to unrelated farms |
| Veterinary / agricultural expert | Review consented records and communicate professional guidance | Identity and qualifications must be verified; advice authorship remains explicit |
| Organisation / programme manager | Monitor permitted aggregated operations and support participating farms | Access must be purpose-limited, consent-aware and auditable |
| Platform operator | Maintain the service and respond to operational/security events | Privileged access is limited, monitored and never treated as routine farm access |

## 5. Product value proposition

PoultryGuard AI aims to provide one coherent operational record and decision-support experience for poultry farms:

- **Operational clarity:** farm, flock, production, health, inventory, sales and cost records connect through stable domain identities.
- **Production understanding:** metrics explain their calculation and source data rather than presenting unexplained scores.
- **Traceable evidence:** users can distinguish original observations, corrections, automated data, retrieved references and generated advice.
- **Poultry-specific workflows:** layer and broiler production requirements are represented explicitly, with breeder and dual-purpose workflows added without discarding the shared foundation.
- **Practical intelligence:** descriptive analytics and explainable rules precede anomaly detection and validated forecasting.
- **Human expertise:** professional support complements, never is impersonated or replaced by, the AI assistant.
- **Local suitability:** responsive workflows, language and connectivity assumptions are researched with the intended communities.

## 6. Complete product modules

| Module | Intended responsibility | Current implementation at baseline |
|---|---|---|
| Farm and flock management | Farm profiles, flock identity, production cycle and traceable population history | Farm profiles, flock records and daily records exist in the local Streamlit/SQLite application |
| Layer production | Egg collection, grading, hen-day/hen-housed output, egg mass, feed and flock performance | Not implemented as a dedicated layer workflow |
| Broiler production | Placement, mortality/culling, weight sampling, growth, FCR, livability and market performance | Not implemented as a dedicated broiler workflow |
| Breeder and dual-purpose management | Breeder-specific reproduction/hatchability workflows and dual-purpose production objectives | Not implemented |
| Poultry health and biosecurity | Health observations, vaccinations, treatments, biosecurity checks, tasks and escalation | Not implemented as structured workflows |
| Feed and medication inventory | Purchases, batches/lots, receipts, use, adjustments, expiry and on-hand balances | Not implemented |
| Egg and bird sales | Saleable stock, orders, dispatch, returns, buyers and sales ledger | Not implemented |
| Farm expenses and profitability | Categorised costs, income, cashflow and transparent contribution/profit measures | Not implemented |
| Environmental and sensor intelligence | Manual observations first; later devices, calibration, telemetry and monitoring | Manual temperature/humidity fields and a measurement-provenance foundation exist; automated ingestion does not |
| Farm analytics and reporting | Descriptive, period-aware measures and export/reporting | Flock analytics over current daily records exist |
| AI Knowledge Assistant | Retrieval over curated poultry knowledge, source display and generated answers | Working RAG prototype; local Sentence Transformer/FAISS retrieval and Groq-backed generation |
| Explainable AI insights and alerts | Evidence-linked rules, alert lifecycle, acknowledgement and escalation | Not implemented; charts and descriptive summaries are not automated alerts |
| Machine learning and predictive intelligence | Evaluated, versioned forecasts with uncertainty and human review | Not implemented; current answer generation is not a predictive model |
| Veterinary and agricultural expert support | Consent-based referrals and professional-led communication | Not implemented |
| Multi-user and multi-farm management | Authentication, roles, membership and farm-level access isolation | Not implemented in current local single-user runtime |
| Cloud and international expansion | Secure, observable, recoverable service, localization and region-aware operation | Not implemented; provider and production topology remain undecided |

## 7. User journeys

### Farmer / owner journey

1. Create a farm profile and identify the intended production context.
2. Create a flock and record placement/starting population with source and date.
3. Record routine events and measurements using clear units and prompts; missing is not silently treated as zero.
4. Review flock status, production trends, stock and financial summaries with visible periods and calculation definitions.
5. Investigate an insight by opening its source records, rule or knowledge references.
6. Ask the Knowledge Assistant a question and inspect cited source material and limitations.
7. Edit ordinary profile details through normal update workflows; correct consequential production observations through a controlled request/review workflow that preserves the original, reason, timestamp, actor when available and supersession history.
8. Choose whether to share selected records with a qualified expert and retain the consultation history.

### Farm manager / worker journey

1. Join only a farm to which the manager has been explicitly invited.
2. See assigned farms, flocks and permitted tasks.
3. Enter or review production events, stock movements and observations with validation before submission.
4. Resolve visible data-quality issues or route them to an authorised reviewer.
5. See a clear audit trail of who recorded, changed, reviewed or exported information.

### Expert journey

1. Complete identity and professional-role verification before receiving expert access.
2. Receive a farmer-initiated request with stated purpose and explicit data-sharing scope.
3. Review only the records the farmer has consented to share.
4. Provide attributed professional guidance, identify uncertainty and recommend in-person/emergency escalation where appropriate.
5. Close or follow up the case while preserving the original request, shared scope and response history.

## 8. Competitive differentiation hypotheses

These are hypotheses to validate through user research and competitor analysis, not proven advantages:

- Poultry-specific production workflows spanning layers, broilers, breeders and dual-purpose flocks.
- A connected population movement and measurement history that explains how reported flock status was derived.
- Farm records, inventory, sales, expenses, analytics and knowledge support connected without conflating their underlying ledgers.
- Local-first workflows and offline-aware operation for farms with variable connectivity.
- Source-visible knowledge responses and human escalation rather than opaque AI-only recommendations.
- Transparent formulas, provenance and uncertainty that make farm insights auditable.
- Expert review and local language/context designed into the product rather than added as cosmetic localization.

## 9. Business model direction

Potential models for validation include farm subscriptions by farm/flock or operational tier, paid advanced reporting, organization or cooperative plans, and carefully governed expert-support services. Any model must be tested for affordability, purchasing behavior, seasonality, connectivity and support cost.

No final pricing, free-tier boundary, per-seat/per-farm metric, payment provider, partner commission, data monetization or revenue forecast is approved by this blueprint. Farm data must not be sold or repurposed without a lawful basis, transparent purpose and meaningful user control. Commercial incentives must not compromise clinical boundaries or independent professional judgement.

### Pre-validation development cost policy

Before validated funding or revenue, prefer local development, open-source tools and provider-neutral interfaces. Avoid recurring paid services as hard dependencies for development, testing or the core demonstration; do not make essential workflows depend on free tiers that may expire, pause or require an upgrade. A paid recurring dependency requires an explicit architecture decision, cost assessment, approval and exit/migration plan. Keep external AI-provider availability separate from deterministic local tests and core demonstration setup. The current Groq-backed Knowledge Assistant remains a documented online dependency for live answer generation; it is not an offline capability.

## 10. Product principles

1. Preserve all sixteen long-term capabilities in this blueprint and roadmap.
2. Build from real user workflows and professional/domain review, not assumed farm practices.
3. Record events and observations in their original context; do not silently rewrite history.
4. Distinguish placed, derived, observed, transferred, sold, dead and culled populations.
5. Never silently substitute initial flock population for actual live-bird population.
6. Keep egg production, graded egg quality, egg inventory and egg sales as distinct but connected concepts.
7. Define every production calculation with a named variant, period, unit, numerator, denominator and source observations.
8. Treat AI as decision support; do not represent it as veterinary diagnosis or treatment.
9. Make missingness, uncertainty, source and limitations visible.
10. Collect only necessary data; give users control over access, sharing, retention and export.
11. Prefer a modular monolith and proven tools until evidence requires another boundary.
12. Design for accessibility, responsive use, local language and intermittent connectivity.
13. Make no impact, safety, accuracy or compliance claim without appropriate evidence.

## 11. Development horizons

### Horizon 1 — Presentation-ready product

Deliver a credible, coherent, testable product experience grounded in trustworthy production data. Priorities are production-data foundations, layer management, broiler management and premium UX. Build on existing services, repositories, Unit of Work, migrations and provenance foundations; do not reimplement or bypass them. Include clear farm/flock setup, population history, operational analytics, knowledge sources, safe empty/error states and a demonstrable end-to-end workflow. “Presentation-ready” does not mean production-secure or commercially validated.

**Immediate conference demonstration (within Horizon 1):** demonstrate the actual running application using only implemented, verified functionality and an isolated, repeatably seeded synthetic dataset. Show current farm/flock registration, daily-record entry, retrieval and analytics; the Knowledge Assistant may be shown only as a live online capability when Groq is configured and reachable. Explicitly identify dedicated layer and broiler workflows, reviewed production calculations, offline synchronization and other unfinished capabilities as planned. Do not simulate or present unfinished flows as implemented. Passing this immediate gate does not complete Horizon 1.

**Full Horizon 1 workflow demonstration (later gate):** after the Horizon 1 layer and broiler workflows, reviewed production calculations, correction workflow, UX testing and other H1 requirements are implemented, demonstrate those capabilities in the actual application using isolated synthetic farm, layer and broiler scenarios. Include safe setup/reset, complete launch instructions, application smoke tests and explicit implemented/planned labels. Synthetic results must never appear to be real farm outcomes. Passing this fuller gate is evidence for the demonstrated scope only; it does not automatically close all Horizon 1 work packages.

### Horizon 2 — Defensible commercial business

Validate a real customer problem, repeated usage, support model, affordability and willingness to pay. Add secure multi-user/multi-farm operations, core health/biosecurity and inventory, egg/bird sales, expenses/profitability, dependable reporting, professional support and operational cloud foundations. Conduct farmer and professional pilots; resolve privacy, security, service reliability, data recovery, onboarding and support obligations before commercial claims.

### Long-term expansion — Connected, predictive and scalable poultry intelligence

Extend production workflows to breeders and dual-purpose flocks; integrate appropriately validated sensors; develop explainable anomaly detection and then validated forecasting; expand languages, geographies, expert networks and cloud capacity. Each model and market expansion depends on representative data, review, operational readiness and evidence. These are capabilities to earn through validation, not launch promises.

English and Hausa are the initial localization priorities, subject to fluent user and poultry-domain review. Localization includes reviewed translation catalogues and regional terminology as well as units, date and currency presentation; it must not change canonical stored values or imply that machine translation is approved poultry guidance.

## 12. Product success indicators

Establish baselines and targets through discovery and pilot design; this blueprint does not invent target values.

- **Activation and usability:** setup completion, time to complete core tasks, task success, error/recovery rate and observed usability feedback.
- **Record quality:** required-field completeness, valid units, correction frequency, late entry, duplicate rate and unresolved reconciliation count.
- **Production usefulness:** adoption of relevant production workflows, regular review of flock summaries and user-reported decision usefulness.
- **Trust and safety:** source visibility, comprehension of uncertainty, rate and severity of incorrect/unsafe outputs, appropriate professional escalation.
- **Commercial viability:** repeated active farms, retention, support burden, conversion/willingness-to-pay evidence and sustainable delivery cost.
- **Service quality:** availability, data-loss incidents, restore success, sync conflicts, latency and incident resolution.
- **Equity and suitability:** usability across farm sizes, devices, connectivity conditions, languages and relevant accessibility needs.
- **Impact:** biological or economic outcomes measured with an appropriate baseline, comparison design and independent/domain review before attribution.

## 13. Risks and constraints

| Risk / constraint | Product response |
|---|---|
| Incorrect or incomplete poultry formulas, thresholds or clinical content | Use authoritative domain references; document versions and assumptions; obtain qualified poultry/veterinary review before consequential use |
| Poor or inconsistent records | Make provenance, units, data coverage, missingness and correction history explicit; block unsupported inferences |
| Initial bird count mistaken for current live population | Maintain movement events and clearly distinguish observed counts from derived balances |
| AI hallucination or over-trust | Ground retrieval, expose sources and uncertainty, safety test, monitor errors and retain professional escalation |
| Connectivity, device and power constraints | Validate offline workflows, buffered sync and local operating assumptions before committing to hardware/cloud design |
| Privacy, security and farm confidentiality | Least privilege, scoped sharing, secure operations, retention policy, audit and incident response |
| Unproven market economics | Validate customer segments, pricing, acquisition, support and operational cost before scaling |
| Scope and infrastructure overreach | Prioritise horizon outcomes and a modular monolith; defer unnecessary services and vendor choices |
| Historical data integrity | Additive, verified migrations, backups, rehearsal and preservation of original records; no silent backfill |
| Specialist workflows vary by region and production system | Record local variants, source authority and review; do not universalize a single threshold or practice |

## 14. Decisions deliberately left open

The following require discovery, technical comparison or professional approval: target customer and pricing, cloud provider and data residency, production client/API technology, migration/backfill policy for historical values, offline conflict policy, sensor/hardware protocols, authoritative formula variants and target populations, clinical escalation operations, expert qualification workflow, retention periods, localization priorities and pilot success thresholds.
