# Revlyra backend

Python service that serves the Revlyra review-integrity model, the client
management API and a light-mode web console. Everything runs from one process:
FastAPI + SQLite + a trained, calibrated model artifact under `app/model/`.

```
backend/
  app/
    engine/        normalize → evasion → features → detectors → fusion
                   → max-union model → conformal control → triage → explanations
                   (model.py, evidence.py, conformal.py, triage.py, monitor.py)
    dataset/       combinatorial fixture generator + type catalog
    model/         trained artifacts (weights, trees, stack diagnostics,
                   isotonic calibration, evidence LLRs, feature stats,
                   conformal quantiles, metrics)
    api/           HTTP routes (reviews, triage, model evaluation, drift)
    store.py       SQLite persistence and dashboard aggregations
    static/        light-mode console (vanilla HTML/CSS/JS, no build)
    main.py        FastAPI app factory
  scripts/
    train.py             generate data → train → union → calibrate → conformal
                         → evaluate → export
    inspect_types.py     verify every fixture type emits its expected reason codes
  artifacts/datasets/    generated presentation set, test set, manifest (gitignored)
  tests/                 pytest API + engine + model + coverage tests
  var/                   runtime SQLite database (gitignored)
```

## Quickstart

Windows:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

macOS / Linux:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. On first start the service creates
`var/revlyra.db` and seeds the demo queue from
`artifacts/datasets/presentation.json` (all 47 supported types, 515 reviews).
The API docs are at `/docs`.

Verified commands:

```powershell
python -m pytest
python scripts/inspect_types.py --per-type 8
python scripts/train.py --quick        # smoke run
python scripts/train.py                # full run, 32k / 4.5k / 4.5k
```

## Model

The shipped artifact is `app/model/artifacts/revlyra-risk-v3.json`:

- **Max-union ensemble**: L2 logistic regression + 150 gradient-boosted trees
  (depth 3, learning rate 0.06), unioned with `max` and isotonic-calibrated.
  The artifact also records the logistic-stack diagnostics for audit.
- **Isotonic calibration** fitted on a validation split, exported as knots.
- **Learned evidence**: per-reason-code log-likelihood ratios with Beta(1,1)
  shrinkage over 50 codes.
- **Split conformal calibration**: clean/attack score quantiles for a 5%
  false-positive budget, plus measured coverage diagnostics.
- **Feature statistics**: mean, scale and quantile bins for per-review
  contributions and PSI/KS drift monitoring.
- Raw-feature weights and a flat JSON tree ensemble so the TypeScript runtime
  can load the same artifact without a scaler.
- Held-out test split is never used for fitting, model selection or calibration.
- Metrics and curves: `revlyra-risk-v3.evaluation.json`; full training report:
  `revlyra-risk-v3.training.json`; fallback calibration:
  `revlyra-calibration.json`.

Current held-out result (32k train, 4.5k validation, 4.5k test):

| Metric | Union | Hand-tuned fallback |
| --- | ---: | ---: |
| Model F1 | 0.9925 | 0.8181 |
| Model ROC-AUC | 0.9996 | 0.8921 |
| Model PR-AUC | 0.9992 | 0.9085 |
| Model FPR | 0.40% | 1.96% |
| Model ECE | 0.0016 | 0.1575 |
| Engine F1 @ 0.75 | 0.9868 | 0.8344 |
| Engine recall @ 0.75 | 97.49% | 72.02% |
| Engine FPR @ 0.75 | 0.08% | 0.48% |
| Conformal FPR (α 5%) | 4.67% | — |
| Conformal recall | 100% | — |
| Hard-attack recall | 100% | — |

The evaluator reports three layers:

| Layer | What it measures |
| --- | --- |
| Model | Calibrated probability from engineered features |
| Engine | Detectors + family fusion + learned evidence + model, at policy `hold` 0.75 |
| Conformal | Empirical FPR, recall and abstention at the calibration α |

It also compares against the hand-tuned fallback artifact on the same split and
reports per-type recall, hard-slice recall (obfuscated/generated/paraphrase
attacks), ROC/PR curves, reliability, Brier/ECE, a bootstrap F1 interval, and
reason-code coverage.

Synthetic data is a test bed, not a claim of real-world accuracy. The attacks
are deliberately learnable and include hard negatives (busy reviewers, shared
NATs, platform-stripped EXIF, enthusiastic genuine reviews, safety reports).
For production evaluation use reviewer-disjoint labeled data.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | Liveness, model and DB status |
| `GET /api/meta` | Types, policies, families, reason-code catalog, model card |
| `GET /api/summary` | KPIs, bands, decisions, families, trend, activity, model health |
| `GET /api/reviews` | Filter by `q`, `band`, `decision`, `status`, `sampleType`, `safety`, `minScore`, `sort`, `limit`, `offset` |
| `GET /api/reviews/{id}` | Review + full analysis + events |
| `POST /api/reviews/{id}/status` | Human decision: `pending`, `approved`, `escalated`, `removed` |
| `GET /api/triage` | Open decisions ranked by information value (uncertainty, disagreement, conformal abstention, safety) |
| `POST /api/analyze` | Ad-hoc analysis with `review`, `context`, `policy`, `now` |
| `GET /api/types` | Type catalog + demo coverage |
| `GET /api/model` | Model card, ensemble, conformal, evidence, feature importance |
| `GET /api/model/evaluation` | Full held-out evaluation report |
| `GET /api/model/drift` | PSI/KS drift for recent reviews against training quantiles |
| `GET /api/dataset` | Demo stats, split manifest, coverage |
| `POST /api/dataset/generate` | Regenerate the demo queue (`seed`, `reset`) |

The analysis request/response shape matches the TypeScript engine's
`CanonicalReview`, `AnalysisContext` and `AnalysisResult` contracts. Reason
codes are byte-identical.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `REVLYRA_BACKEND_DB` | `backend/var/revlyra.db` | SQLite path |
| `REVLYRA_BACKEND_SEED` | `1` | Seed demo data on empty database |
| `REVLYRA_BACKEND_DEMO_SEED` | `404` | Presentation generator seed |

## Safety invariants

- Safety-incident reviews route to the human channel, floor the decision at
  `escalate`, and are never auto-removed.
- Style signals are suppressed for trauma prose.
- Prompt-injection phrases are sensed and sanitized before any model input.
- Auto-removal is vetoed when the conformal prediction set still contains
  `clean`.
- Every decision keeps its reason codes, contributions, model and policy
  versions, conformal p-values, triage priority, and timestamps in the audit
  trail.

## Limitations

The model is trained on synthetic fixtures generated by
`app/dataset/generator.py`. It is a reference implementation and a demo
workbench, not a validated production fraud detector. See the repository's
`docs/LIMITATIONS.md` for the full caveat list.
