# Changelog

## 0.3.0 — 2026-12-04

The engine release: calibrated risk control, a stacked model, learned evidence,
uncertainty-aware triage, drift monitoring, and adversarial text robustness.

### @revlyra/core

- **Stacked risk model**: logistic regression + 150-tree gradient-boosted
  ensemble combined by a logistic meta-learner. Pure-TypeScript flat-tree
  evaluator; no native dependency. Model artifacts now support
  `kind: "linear" | "tree-ensemble" | "stack"`.
- **Split-conformal risk control** (`scoring/conformal.ts`): empirical p-values
  for clean/manipulation, prediction sets, abstention, and a measured
  false-positive budget. `conformalEvaluate`, `downsampleScores`, `quantile`.
- **Conformal veto**: an auto-removal is downgraded to `escalate` when the
  prediction set still contains `clean`. Configurable per policy
  (`conformal.alpha`, `vetoAutoRemove`, `minCalibrationSize`).
- **Learned evidence fusion** (`scoring/evidence.ts`): per-reason-code
  log-likelihood ratios with Beta(1,1) shrinkage, support gating, confidence
  weighting and a hard cap. `fitEvidenceArtifact` trains the artifact;
  `policy.evidenceWeight` blends it with family fusion.
- **Uncertainty-aware triage** (`scoring/triage.ts`): priority from boundary
  proximity, binary entropy, family disagreement, data completeness, conformal
  abstention and safety routing. `rankForReview` sorts the queue.
- **Drift monitoring** (`model/monitor.ts`): PSI and approximate KS against
  reference quantile bins, with stable/moderate/major severity and direction.
- **Per-review contributions** (`featureContributions`): centred linear
  contributions, sorted by absolute value, exposed as `result.contributions`.
- **Evasion detection** (`normalize/evasion.ts`): leetspeak, letter spacing,
  bidi controls, zero-width characters, homoglyphs, elongation and punctuation
  noise. New `TEXT_EVASION_ATTEMPT` code and five model features. Model numbers
  (`mp3`, `12mm`, `2024`) are excluded.
- **New fields** on `AnalysisResult`: `conformal`, `triage`, `contributions`,
  `evidence`. New policy fields: `evidenceWeight`, `conformal`.
- Policy v1.2.0. Feature spec 1.3.0.

### backend (Python)

- **Model `2026.12.1`**: stacked ensemble, 130 features, isotonic calibration,
  threshold tuning under a 2% FPR budget. Held-out: **F1 0.9932, recall 0.9895,
  precision 0.9970, FPR 0.24%, ROC-AUC 0.9999, ECE 0.0016** (fallback F1
  0.8236). Full engine at 0.75: F1 0.9901, recall 0.9809, FPR 0.04%.
- **Conformal diagnostics**: measured FPR 4.99% at α = 5%, recall 100%.
- **Learned evidence**: 50 reason codes fitted on the training split.
- **Three new adversarial fixture types** (`leet_obfuscation`,
  `spaced_letters`, `bidi_override`) with expected codes and a hard-attack
  slice. Coverage is now 47 types (38 attack, 9 clean) and 100% reason-code
  integrity.
- **New endpoints**: `/api/triage` (information-value queue) and
  `/api/model/drift` (PSI/KS report). `/api/analyze` now returns the engine's
  exact contributions.
- **Console**: Triage view, ensemble/conformal/evidence card, and a drift panel
  on the Model page.
- Model artifacts renamed to `revlyra-risk-v3.*`; a shared
  `revlyra-calibration.json` powers the TypeScript baseline.

### revlyra (platform)

- Charges the same evidence/conformal artifacts through the shared core model,
  so `revlyra analyze` returns `conformal`, `triage`, `contributions` and
  `evidence` without extra configuration.

### Tooling & docs

- New [docs/ENGINE.md](docs/ENGINE.md) (techniques, math, artifacts,
  evaluation), [docs/QUICKSTART.md](docs/QUICKSTART.md) and
  [docs/README.md](docs/README.md) index.
- README rewritten around installation, usage, field semantics and measured
  results.
- DETECTORS (evasion code), ARCHITECTURE (new pipeline stages), TUNING
  (conformal/triage/drift), LIMITATIONS (statistical assumptions) and backend
  README updated.
- Node test suite: 810 → 830+ tests. Backend: 80+ tests including conformal,
  evidence, triage, evasion, API coverage and ensemble artifact checks.
- CI adds a Python job; new release workflow, issue forms, code of conduct and
  citation metadata.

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
