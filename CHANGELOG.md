# Changelog

## 0.3.1 — 2026-12-04

Follow-up release correcting the 0.3.0 engine integration.

### Engine correctness

- **TypeScript now serves the trained artifact.** `packages/core/src/model/trained.json`
  is the same max-union model as the Python backend. The hand-tuned linear
  model remains as `HAND_TUNED_MODEL`. Previously the Node package shipped only
  the hand-tuned model, so the trained engine was Python-only.
- **Max-union ensemble replaces the learned stack.** `max(p_linear, p_trees)` is
  calibrated and threshold-tuned. It generalizes to the independent research
  corpus (recall 1.0, final FPR 0.9%) while retaining held-out F1 0.9925.
- **Fixed Python `rating.meanShift` variance** — the probability weight was
  being applied to the rating instead of the squared deviation. This restored
  TypeScript/Python feature parity.
- **Excluded unstable language-confidence feature** from training; the TS and
  Python language heuristics differ slightly, and the near-constant training
  feature produced a huge coefficient that could flip scores.
- **Cross-runtime parity harness** (`research/parity/`): 149 synthetic cases,
  zero score deltas above 0.05. The same evaluator handles
  `kind: "max-ensemble"` in both runtimes.

### Stored results and API

- Stored review detail now recomputes and returns `conformal`, `triage`,
  `contributions`, and `evidence` from persisted context and the current model.
  This applies to `GET /v1/reviews/:id` and the Python `/api/reviews/{id}`
  drawer.
- `/api/analyze` returns the engine's exact contributions rather than a second
  approximation.
- Fixed the dataset/manifest API test on fresh checkouts where generated
  datasets are gitignored.

### GitHub and release

- Added CodeQL, dependency-review, and a model-report issue form.
- Release workflow can safely refresh an existing tag/release, with regenerated
  notes and replaced package assets.
- Added `SUPPORT.md` and a release badge.
- Node tests: 832 passing; backend: 89 passing; eval gate: 309 cases, recall
  1.0, F1 0.9885, FPR 0.9%.

### Measured result

Held-out model: **F1 0.9925, recall 0.9900, precision 0.9950, FPR 0.40%,
ROC-AUC 0.9996, ECE 0.0016** (fallback F1 0.8181). Full engine @ 0.75:
**F1 0.9868, recall 0.9749, FPR 0.08%**. Conformal α=5%: **FPR 4.67%, recall
100%**; hard-attack recall 100% on 243 cases.

## 0.3.0 — 2026-12-04

Initial engine release: split-conformal risk control, learned evidence fusion,
uncertainty-aware triage, drift monitoring, evasion detection, Python model v3,
new docs and release automation. It shipped a stacked ensemble and a hand-tuned
TypeScript default. **0.3.1 supersedes it**: it wires the trained artifact into
TypeScript, replaces the stack with the better-generalizing max-union, fixes the
Python rating-variance parity bug, and recomputes the new fields for stored
reviews. Use 0.3.1 for current behavior and metrics.

## 0.2.0 — superseded by 0.3.0

Aligned with the architectural reforms in "Online Review Ecosystem Challenges"
(docs/Online Review Ecosystem Challenges.md): distributional transparency,
LLM supply-shock defenses, safety-review isolation, DSA-style due process, and
FTC §465 / DMCCA compliance surfaces.

### @revlyra/core

- **Reason-code registry** (`src/codes.ts`): every signal code centralized;
  shared `SELECTION_*` exclusion reasons.
- **Prompt-injection defense** (report §3.2): `TEXT_PROMPT_INJECTION` (capped
  0.6, quote-discounted) plus a `modelText` sanitizer that neutralizes
  operator-phrases before any semantic/LLM tier consumes review text.
- **Safety-review routing** (report §2.2/§5.1): `SAFETY_REVIEW` from
  incident-first cues floors decisions at `escalate` (human channel), blocks
  auto-removal, and suppresses style signals (×0.3) so trauma prose is not
  punished; `result.safety` carries the routed categories. Score is unaffected.
- **FTC §465 policy signals**: `POLICY_CONDITIONAL_INCENTIVE` (§465.4),
  `POLICY_UNDISCLOSED_INSIDER` (§465.5, driven by
  `CanonicalReview.reviewerRelationship`), `POLICY_REVIEW_SUPPRESSION_OFFER`
  (§465.7), `POLICY_GATING_EVIDENCE`, `POLICY_ENGAGEMENT_PURCHASE` (§465.8).
- **Heterogeneous campaign graph** (CARE-GNN direction): same-template,
  same-media, same-device, and same-subnet group edges with edge-kind
  diversity in campaign scoring; single-kind rings require temporal cohesion
  so NAT/shared networks stay unpunished.
- **Trust-weighted rating v1.1** (report §1/§5.1): recency decay
  (`recencyHalfLifeDays` default 120), verified-purchase weighting
  (+1.15/×0.9), weighted std-dev, and a `distributionSignals` block
  (mode, polarization, `allPositiveSuspicion`, verified share, 90-day recent
  weight, median age). The J-shaped-distribution finding (Hu–Pavlou–Zhang) is
  surfaced instead of the bare mean.
- **Selector**: `ensureCritical` guarantees one 1–3★ representative per
  present bucket (description–experience gap) and every dropped review is
  listed in `exclusions` with a stable reason.
- `BEH_PRIOR_FLAGS` now consumes overturned-appeal history (previously dead).
- Policy v1.1.0 with `safety`/`integrity` sections in all presets.

### backend (Python)

- **New self-contained service**: FastAPI + SQLite + uvicorn under `backend/`,
  with a light-mode client console at `/` and JSON API under `/api`.
- **Trained risk model** (`2026.11.2`): 32,000 train / 4,500 validation / 4,500
  held-out test cases over 125 engineered features, L2 logistic regression,
  isotonic calibration, threshold tuning under a 2% FPR budget. Held-out:
  F1 0.9853, ROC-AUC 0.9992, FPR 0.94%; full engine F1 0.9744 vs 0.7973 for
  the hand-tuned fallback.
- **Every supported fixture type** (44: 35 attack, 9 clean hard negatives) has
  generated mock data, expected reason codes, a presentation set and a
  held-out test set. The type catalog, per-type recall and coverage are exposed
  in the API and dataset page.
- **Evidence features**: declared relationship, rating-gate and purchased-
  engagement metadata, text/media match presence, campaign score and semantic
  hints are now available to the model in both runtimes.
- **Rating bimodality**: threshold raised from 0.6 to 0.8 because the J-shaped
  marketplace baseline itself scores ~0.66; this stops a weak signal from
  appearing on almost every review.

### revlyra (platform)

- **Statement of reasons** (DSA Art. 17): `revlyra.sor/0.1` JSON/markdown via
  `GET /v1/reviews/:id/statement-of-reasons` and `revlyra
  statement-of-reasons`; issuance audited with an evidence digest.
- **Appeals** (DSA Art. 20): `POST /v1/appeals/:id/adjudication` with a
  required human handler identity, SLA promise (`REVLYRA_APPEAL_SLA_DAYS`),
  outcome notes, webhook `appeal.resolved`, and reviewer history updates.
- **Notices** (DSA Art. 16): `notices` table + CRUD routes +
  `notice.received`/status workflow for complaint/legal/authority filings.
- **Transparency & fairness report** (DSA Art. 15/24; DMCCA proportionate
  steps): `GET /v1/admin/transparency` and `revlyra transparency` with
  decision histograms, appeal overturn rates, SLA breaches, automation share,
  notices, and fairness groups (flag/overturn share by language and length).
- **Identity-key scrubbing** (Glassdoor guardrail): identity-shaped metadata
  keys stripped pre-persistence under default-on
  `REVLYRA_IDENTITY_MINIMIZATION`, audited per strip.
- Campaigns job feeds the heterogeneous edges from reviews/media tables.
- API keys: prefixes are now underscore-free (fixes a `extractApiKeyPrefix`
  ambiguity flake).
- Webhooks: `safety.escalated`, `appeal.resolved`, `notice.received`.

### @revlyra/sdk

- `getStatementOfReasons`, `adjudicateAppeal`, `createNotice`, `listNotices`,
  and admin `transparencyReport`.

### Tooling & docs

- Eval corpus extended with prompt-injection, conditional-incentive,
  suppression-offer, insider, and safety-clean cases; `pnpm eval` now asserts
  expected reason codes per class and that routed safety reviews are never
  auto-removed (threshold gate unchanged: recall ≥ .85, F1 ≥ .85, FPR ≤ 3%).
- Docs: DETECTORS (new code tables), ARCHITECTURE (pipeline, selector,
  integrity, SoR, transparency), COMPLIANCE (per-regulation control mapping),
  PRIVACY (identity scrubbing + notice/appeal retention), SECURITY and
  THREAT-MODEL (injection adversary), LIMITATIONS (weighting/statistics
  caveats), TUNING (document-driven knobs).
- 97 tests (was 59) covering the new detectors, routing, selector guarantee,
  migration guard, store governance methods, DSA HTTP surface, and SDK
  methods.

## 0.1.0 — unreleased

Initial implementation.
- `@revlyra/core`: normalized pipeline, fingerprints, ten detector families,
  calibrated fusion, reasons, selector, integrity, campaign graph.
- `revlyra`: SQLite/Postgres stores, six source adapters, media hashing, jobs,
  Fastify API, CLI, tenant API keys, licenses/leases, signed webhooks, audit chain.
- `@revlyra/sdk`: isomorphic client and webhook verification.
- `@revlyra/transformer`: optional local embeddings/classifier tier.
- `@revlyra/license-server`: reference Ed25519 license and lease control plane.
- 59 unit/integration tests; CLI, API, source scan, and license lease smoke-tested
  end to end.
- Synthetic evaluation harness (`pnpm eval`) with exact/near duplicate, campaign,
  burst, media-reuse, and rating-bomb attacks.
