# Revlyra

[![CI](https://github.com/thesubh213/revlyra/actions/workflows/ci.yml/badge.svg)](https://github.com/thesubh213/revlyra/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/thesubh213/revlyra)](https://github.com/thesubh213/revlyra/releases)
![Node](https://img.shields.io/badge/node-%E2%89%A522.13-339933)
[![Contributing](https://img.shields.io/badge/contributing-guide-8A2BE2)](CONTRIBUTING.md)

**A self-hosted review integrity engine.** Score reviews for manipulation risk,
explain every decision, select the most trustworthy reviews for display, and
compute a trust-weighted rating. It runs inside your infrastructure, reads your
review data read-only, and keeps the evidence auditable.

Revlyra produces calibrated risk signals, not proof that a review is fake. No
detector catches every coordinated campaign. See
[docs/LIMITATIONS.md](docs/LIMITATIONS.md).

---

## What's new in 0.3.1

This release is an engine upgrade, not a UI refresh.
- **Union risk model.** A logistic base model and a 150-tree
  gradient-boosted ensemble are combined by a conservative max-union rule,
  then isotonic-calibrated. On the bundled held-out split: **F1 0.9925, recall
  0.9900, FPR 0.40%, ROC-AUC 0.9996** — versus F1 0.8181 for the previous
  hand-tuned fallback.
- **Split-conformal risk control.** The engine reports empirical p-values and a
  prediction set for every review. A measured **4.67% FPR at a 5% target**,
  with auto-removal vetoed whenever `clean` cannot be excluded.
- **Learned evidence fusion.** Per-reason-code log-likelihood ratios are fitted
  from labelled data with Beta shrinkage, so detector reliability is learned
  instead of hard-coded. 50 codes currently carry support.
- **Uncertainty-aware triage.** A new queue ranks reviews by information value:
  boundary proximity, family disagreement, conformal abstention, missing
  context, and safety routing — not just raw risk.
- **Drift monitoring.** PSI and approximate KS are computed against training
  quantiles for every model feature (`/api/model/drift`,
  `auditFeatureDrift()`).
- **Evasion detection.** Leetspeak, letter spacing, bidi controls, zero-width
  characters, and homoglyphs produce `TEXT_EVASION_ATTEMPT` and new model
  features. Three new adversarial fixture types cover them.
- **47 fixture types, 50 reason codes, 129 model features**, all covered by the
  reason-code integrity gate.

Full details and caveats: [docs/ENGINE.md](docs/ENGINE.md) and
[CHANGELOG.md](CHANGELOG.md).

---

## Quickstart

Requirements: **Node.js 22.13+ or 24 LTS**.

```bash
npm install revlyra
npx revlyra init     # creates .env.local, SQLite DB, dev license and API key
npx revlyra serve    # http://127.0.0.1:8787
```

Analyze a review from the CLI:

```bash
npx revlyra analyze \
  --text "The 12mm chuck holds bits securely and the battery lasted about four hours." \
  --rating 4 --item drill-1 --reviewer user-1
```

Or call the API:

```bash
curl -X POST http://127.0.0.1:8787/v1/reviews/analyze \
  -H "Authorization: Bearer $REVLYRA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "review": {
      "itemId": "drill-1",
      "reviewerId": "user-1",
      "rating": 5,
      "text": "Best product ever!!! Works perfectly and the quality is amazing.",
      "submittedAt": "2026-12-01T10:00:00Z"
    }
  }'
```

```json
{
  "reviewId": "…",
  "score": 0.94,
  "band": "critical",
  "decision": "escalate",
  "confidence": 0.82,
  "conformal": {
    "alpha": 0.05,
    "pClean": 0.001,
    "predictionSet": ["manipulation"],
    "abstain": false
  },
  "reasons": [{ "code": "TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT", "contribution": 2.6 }]
}
```

The Python management console (optional, self-contained) is a separate
FastAPI service with a trained model and a light evidence ledger:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. It seeds 515 demo reviews covering all 47 fixture
types. See [backend/README.md](backend/README.md).

**Step-by-step guide:** [docs/QUICKSTART.md](docs/QUICKSTART.md).

---

## How it works

```
review
  → normalize (Unicode, invisible chars, homoglyphs, contacts, injection)
  → fingerprint (exact hash, SimHash, MinHash bands)
  → features (content, behaviour, temporal, network, media, rating, meta)
  → detectors (11 detectors, 50 stable reason codes)
  → fusion (family aggregation + logistic + trees + learned evidence)
  → calibration (isotonic)
  → conformal risk control (p-values, prediction set, FPR budget)
  → decision (allow / label / downrank / hold / escalate / remove)
  → explain (contributions, reasons, triage priority)
```

Three properties matter more than any single detector:
1. **Detectors are independent and auditable.** Each emits a stable code,
   severity, confidence, and redacted evidence. None of them makes the final
   decision.
2. **Fusion is learned, not hand-weighted only.** Family weights are a policy
   prior; per-code log-likelihood ratios are fitted from labelled data; the
   model is a union of a logistic and a tree ensemble; the final probability is
   isotonic-calibrated.
3. **Uncertainty is explicit.** Conformal p-values bound the false-positive
   rate without distributional assumptions, and triage sends ambiguous reviews
   to humans instead of guessing.

### What the fields mean

| Field           | Meaning                                                                                      |
| --------------- | -------------------------------------------------------------------------------------------- |
| `score`         | Fused risk in `[0, 1]`. A ranking signal, not a probability of fraud.                        |
| `band`          | `low` / `medium` / `high` / `critical` from policy thresholds.                               |
| `decision`      | `allow`, `label`, `downrank`, `hold`, `escalate`, `remove`.                                  |
| `confidence`    | Reliability of this decision given data completeness and signal agreement.                   |
| `conformal`     | Empirical p-values and the set of labels not excluded at `alpha`. Both labels means abstain. |
| `triage`        | Human-review priority and the reasons behind it.                                             |
| `contributions` | Signed model contributions per feature, centred on the training mean.                        |
| `reasons`       | Stable reason codes with contribution, severity, confidence, evidence.                       |

### Safety invariants

- A review reporting a personal-safety incident routes to a human channel,
  floors the decision at `escalate`, and is never auto-removed.
- Style signals are suppressed for trauma prose.
- Prompt-injection phrases are sensed and sanitized before any model tier sees
  the text.
- Anonymous-account identifiers are HMACs; raw IPs are never persisted.
- Source adapters run in read-only transactions and never write back.

---

## Model performance

Backend model `2026.12.1`, feature spec `1.3.0`. Trained on 32,000 synthetic
cases, validated on 4,500, evaluated once on 4,500 held-out cases.

| Metric              | Union model | Hand-tuned fallback |
| ------------------- | ----------: | ------------------: |
| F1                  |  **0.9925** |              0.8181 |
| Recall              |  **0.9900** |              0.7091 |
| Precision           |  **0.9950** |              0.9665 |
| False-positive rate |   **0.40%** |               1.96% |
| ROC-AUC             |  **0.9996** |              0.8921 |
| Brier               |  **0.0053** |              0.1474 |
| ECE                 |  **0.0016** |              0.1575 |

Full engine (detectors + fusion + model) at the 0.75 hold threshold: **F1
0.9868, recall 0.9749, FPR 0.08%**. Conformal at `alpha = 0.05`: **4.67% FPR,
100% recall**.

> **These numbers are synthetic.** The fixture generator deliberately makes
> attacks learnable and includes hard negatives (busy reviewers, shared NATs,
> stripped EXIF, enthusiastic genuine reviews, safety reports). They validate
> the pipeline and guard against regressions. They are not a claim of
> real-world accuracy. Evaluate on reviewer-disjoint labelled data before
> production use.

---

## Packages

| Package                   | Purpose                                                                                  |
| ------------------------- | ---------------------------------------------------------------------------------------- |
| `revlyra`                 | Node runtime: store, sources, media, jobs, Fastify server, CLI                           |
| `@revlyra/core`           | Runtime-neutral engine: normalization, fingerprints, detectors, scoring, selector, graph |
| `@revlyra/sdk`            | Isomorphic HTTP client + webhook signature verification                                  |
| `@revlyra/transformer`    | Optional local embeddings/classifier tier (transformers.js/ONNX)                         |
| `@revlyra/license-server` | Reference vendor control plane for signed licenses and leases                            |

The core package has no `node:` imports and can be bundled for edge/serverless.

### Use the core engine directly

```ts
import { analyzeReview } from '@revlyra/core';

const result = analyzeReview(
  {
    id: 'r1',
    itemId: 'drill-1',
    reviewerId: 'user-1',
    rating: 5,
    text: 'Best product ever. Works perfectly!',
    submittedAt: '2026-12-01T10:00:00Z',
  },
  {
    reviewer: { id: 'user-1', totalReviews: 1, reviewsLast24h: 6 },
    corpus: { totalReviews: 1200 },
  },
);

console.log(result.score, result.decision, result.triage, result.conformal);
```

### Use the utilities

```ts
import { auditModelDrift, fitEvidenceArtifact, rankForReview, triageAnalysis } from '@revlyra/core';
```

---

## CLI

```bash
revlyra init                     # setup
revlyra keygen --write-env       # new 30-day dev license
revlyra key create --tenant acme # tenant API key (shown once)
revlyra source add --kind files --file reviews.json
revlyra source test <id>
revlyra scan --source <id>
revlyra analyze --text "..." --rating 5
revlyra explain <review-id>
revlyra statement-of-reasons <review-id>   # DSA Art. 17 artifact
revlyra report --item <id> --html --out report.html
revlyra select --item <id> --limit 10
revlyra campaigns detect
revlyra campaigns list
revlyra appeals list                       # DSA Art. 20 workflows
revlyra appeals resolve <id> --outcome overturned --handler staffer-42
revlyra notices add --review <id> --type complaint --claim "..."
revlyra transparency --html --out report.html
revlyra serve
revlyra worker
revlyra doctor
revlyra bench
revlyra audit verify
```

All commands support `--json`.

---

## Configuration

| Variable                          | Purpose                                       | Default                 |
| --------------------------------- | --------------------------------------------- | ----------------------- |
| `REVLYRA_LICENSE_KEY`             | Dev or signed production license              | required                |
| `REVLYRA_LICENSE_PUBLIC_KEY`      | Ed25519 public key for signed licenses/leases | unset                   |
| `REVLYRA_LICENSE_SERVER`          | Online lease/revocation endpoint              | unset                   |
| `REVLYRA_PII_PEPPER`              | HMAC pepper for identifiers                   | generated               |
| `REVLYRA_ADMIN_KEY`               | Admin API key                                 | generated               |
| `REVLYRA_API_KEY`                 | First tenant API key                          | generated               |
| `REVLYRA_DB_DRIVER`               | `sqlite` or `postgres`                        | `sqlite`                |
| `REVLYRA_DB_PATH`                 | SQLite path                                   | `./.revlyra/revlyra.db` |
| `REVLYRA_DATABASE_URL`            | Postgres URL                                  | unset                   |
| `REVLYRA_HOST` / `REVLYRA_PORT`   | Server bind                                   | `127.0.0.1` / `8787`    |
| `REVLYRA_WORKER`                  | `inline`, `worker`, `off`                     | `inline`                |
| `REVLYRA_MEDIA_ENABLED`           | Enable image hashing                          | `false`                 |
| `REVLYRA_TRANSFORMER`             | Enable semantic tier                          | `false`                 |
| `REVLYRA_MODEL_DOWNLOAD`          | Consent to download models                    | `0`                     |
| `REVLYRA_RETENTION_DAYS`          | Review text retention                         | `180`                   |
| `REVLYRA_POLICY`                  | Preset or policy file                         | `balanced`              |
| `REVLYRA_WEBHOOK_URL` / `_SECRET` | Signed outbound webhooks                      | unset                   |
| `REVLYRA_APPEAL_SLA_DAYS`         | Appeal response promise (DSA Art. 20)         | `30`                    |
| `REVLYRA_SOR_TERRITORY`           | Statement-of-reasons locality                 | `global`                |
| `REVLYRA_IDENTITY_MINIMIZATION`   | Scrub identity-shaped metadata keys           | `1`                     |

See [.env.example](.env.example).

---

## Docs

- [Quickstart](docs/QUICKSTART.md) — from zero to a scored review in five steps
- [Engine and model](docs/ENGINE.md) — techniques, math, artifacts, evaluation
- [Architecture](docs/ARCHITECTURE.md) — pipeline, stores, jobs, extensibility
- [Detector catalog](docs/DETECTORS.md) — all 50 reason codes and triggers
- [HTTP API](docs/API.md) — endpoints, schemas, errors
- [Source adapters](docs/ADAPTERS.md) — read-only database and file ingestion
- [Tuning](docs/TUNING.md) — policies, thresholds, calibration, drift
- [Security](docs/SECURITY.md) and [threat model](docs/THREAT-MODEL.md)
- [Privacy](docs/PRIVACY.md)
- [Compliance](docs/COMPLIANCE.md) — FTC §465, EU DSA, UK DMCCA
- [Limitations](docs/LIMITATIONS.md) — read this before deploying
- [Backend guide](backend/README.md) — Python model, API and console
- [Support](SUPPORT.md) and [Code of Conduct](CODE_OF_CONDUCT.md)
- [Changelog](CHANGELOG.md)

---

## Development

```bash
corepack enable
pnpm install
pnpm build
pnpm typecheck
pnpm test
pnpm lint
pnpm --filter revlyra exec revlyra doctor
```

Backend:

```bash
cd backend
python -m pytest
python scripts/inspect_types.py --per-type 8
python scripts/train.py --quick        # smoke run
python scripts/train.py                # full 32k / 4.5k / 4.5k run
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for ground rules (reason-code stability,
privacy invariants, safety-routing invariants) and [SECURITY.md](SECURITY.md)
for private vulnerability reporting.

---

## License

Source-available for development and evaluation; final redistribution terms are
pending (FSL-1.1-ALv2 is the recommended candidate). Commercial use requires a
license. See [LICENSE](LICENSE).

---

## Research basis

Revlyra's design draws on the fake-review detection literature (Yelp's
behavioural filter, burstiness/co-bursting, FRAUDAR dense blocks, review graphs,
psycholinguistic deception features, perceptual hashing) and on current work in
distribution-free risk control and weak supervision:
- Angelopoulos & Bates, _A Gentle Introduction to Conformal Prediction_ (2021).
- Dual-threshold conformal risk control for graph anomaly detection
  (CUR-GAD, 2026).
- Label aggregation / weak supervision over noisy labeling functions
  (Learned Label Aggregation for Weak Supervision, 2022).
- Knowledge-graph-assisted detection of human vs. LLM-generated fake reviews
  (RANLP 2025) and transfer-learning detection of refund-driven fake reviews
  (EAAI 2025).
- The distributional-transparency, safety-routing, and due-process surfaces
  follow the structural findings in _Architecture of Digital Trust_.

The full reading list and the mapping from technique to code is in
[docs/ENGINE.md](docs/ENGINE.md#research-basis) and
[docs/DETECTORS.md](docs/DETECTORS.md#research-basis).
