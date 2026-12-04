# Engine and model

This document explains what the engine actually computes, why each technique is
there, and how to reproduce the numbers. It is written for engineers who need
to tune, audit, or replace parts of the system.

## 1. Layers

| Layer             | Runs in     | Purpose                                               |
| ----------------- | ----------- | ----------------------------------------------------- |
| Normalization     | TS + Python | Canonical text, fingerprints, injection sanitization  |
| Detectors         | TS + Python | Independent evidence emitters, 50 stable reason codes |
| Family fusion     | TS + Python | Policy prior over signal families                     |
| Learned evidence  | TS + Python | Per-code log-likelihood ratios from labelled data     |
| Risk model        | TS + Python | Max-union logistic + gradient-boosted trees           |
| Calibration       | TS + Python | Isotonic probability calibration                      |
| Conformal control | TS + Python | Distribution-free FPR/FNR budgets and abstention      |
| Triage            | TS + Python | Human-review priority from uncertainty                |
| Drift monitor     | TS + Python | PSI / approximate KS against training quantiles       |

The TypeScript core is runtime-neutral. The Python backend mirrors the same
feature names and reason codes so one artifact can be consumed by either
runtime.

## 2. Features

129 engineered features, all finite floats, grouped by prefix:
- `text.*` — length, specificity, genericness, promo density, sentiment/rating
  gap, LLM-style, duplication, obfuscation, evasion.
- `beh.*` — account age, velocity, rating deviation, entropy, five-star ratio,
  prior flags, category hopping, appeals overturned.
- `temp.*` — Poisson burst surprise, inter-arrival CV, impossible intervals,
  synchronization, signup-to-review latency.
- `net.*` — device/subnet reuse, headless UA, datacenter ASN, locale mismatch,
  subnet concentration.
- `media.*` — exact/near reuse, EXIF stripping, edit software, screenshot,
  timestamp mismatch, provisional state.
- `rating.*` — excess five-star, chi-square severity, bimodality, mean shift.
- `meta.*` — context availability, declared relationship, gating/purchased
  engagement metadata, campaign and semantic hints, evasion score.

Missing context degrades to neutral defaults; `meta.*` availability flags let
the model discount absent evidence instead of treating it as clean.

## 3. Detectors and evidence

Every detector returns `Signal` objects:

```ts
{
  code: string;        // stable reason code
  family: SignalFamily;
  severity: number;    // 0..1, strength of the pattern
  confidence: number;  // 0..1, reliability of the observation
  hard?: boolean;      // exact cross-account duplicate / shared image
  evidence: object;    // redacted, auditable
  explanation: string;
}
```

Family aggregation uses the strongest signal plus a small corroboration bonus:

```
familyScore = max(severity × confidence)
            + 0.15 × min(1, corroboratingSignals / 3)
```

### Learned evidence fusion

Hand-set family weights are a useful prior but they cannot express that
`TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT` is stronger than `TEXT_GENERIC`. We fit a
per-code log-likelihood ratio with Beta(1,1) smoothing:

```
LLR(code) = log( (tp_code + 1) / (positives + 2) )
          - log( (fp_code + 1) / (negatives + 2) )
```

and sum it in log-odds space, weighted by detector confidence and capped to
`[-3, 6]`:

```
evidenceLogit = Σ LLR(code) × confidence × (hard ? 1.25 : 1)
```

`policy.evidenceWeight` (default `0.2`) blends this with family fusion. Rare
codes with support below 30 are ignored, and the LLR itself is clipped to
`[-2, 5]`. This is the classical naive-Bayes evidence combination used by
data-programming label models, with hard shrinkage for low support.

Generated artifact: `backend/app/model/artifacts/revlyra-risk-v3.json`
(`evidence` block). The default TypeScript artifact
(`packages/core/src/model/trained.json`) is the same file; the fallback
hand-tuned calibration lives in `packages/core/src/model/calibration.json`.

## 4. Risk model

The current model is a **union** of two base learners:
1. **L2 logistic regression** over standardized features. It is monotonic,
   stable, and cheap to explain. A grid selects `C` and class weighting on
   validation PR-AUC.
2. **Gradient-boosted regression trees**, 150 estimators, depth 3, learning
   rate 0.06, subsample 0.9. Trees capture interactions the linear model
   cannot (e.g. new account × device reuse × burst).

The deployed probability is the conservative union:

```
p_union = max(p_linear, p_trees)
```

Why max rather than a learned stack? On the synthetic corpus the two bases fail
on different patterns: the tree base catches context-heavy attacks the linear
base scores near zero, while the linear base catches cases where a tree split
is over-specific. A logistic stack fitted on one generator learned to trust the
linear model too much and dropped recall on the independent research corpus. The
union is a worst-case-safe fusion; isotonic calibration and threshold tuning
restore probability semantics. The artifact still records the stack diagnostics
(`stack` block and `evaluation.ensemble`) for audit.

Both runtimes walk the flat tree ensemble iteratively — no recursion, no native
dependency. Training verifies the exported trees against sklearn predictions
(max parity error < 1e-5) before writing the artifact. The TypeScript package
ships the same trained artifact as `packages/core/src/model/trained.json`; the
old hand-tuned linear artifact remains available as `HAND_TUNED_MODEL`.

### Calibration

Predicted probabilities are isotonic-calibrated on the validation split. The
artifact stores monotone knots; both runtimes clamp outside the knot range.
`metrics.calibrationStatus` is `1 - ECE`, not ROC-AUC.

### Contributions

For the linear base, per-review contributions are exact:

```
contribution_i = weight_i × (value_i - trainingMean_i)
```

They are sorted by absolute value and exposed as `result.contributions` (top 8
by default). This explains the linear component; tree interactions are
represented through the union but are not decomposed into per-feature Shapley
values.

## 5. Split-conformal risk control

The calibration corpus is split into clean and attack piles. For a new score
`s`:

```
pClean        = (1 + #{clean_i  >= s}) / (nClean + 1)
pManipulation = (1 + #{attack_i <= s}) / (nAttack + 1)
```

A label is kept when its p-value exceeds `alpha`. Excluding `clean` therefore
happens with probability at most `alpha` on exchangeable clean reviews, which
bounds the false-positive rate without assuming a score distribution. When
both labels survive, the result is inconclusive (`abstain`).

Policy defaults: `alpha = 0.05`, `vetoAutoRemove = true`,
`minCalibrationSize = 100`. If the prediction set still contains `clean`, an
auto-removal is vetoed and escalated to a human instead.

Measured on the held-out synthetic split: **FPR 4.67% at a 5% target**, recall
100%, abstain 0%. Saturated synthetic scores leave little overlap, so the
abstain rate is unrealistically low; real traffic will produce a larger
uncertain middle.

Assumptions and limits:
- Exchangeability between calibration and production traffic. If traffic
  drifts, recalibrate.
- The guarantee is marginal over the whole clean population, not for every
  subgroup. Use Mondrian/group-conditional conformal if you need per-segment
  guarantees.
- `alpha` is a policy choice. Lower alpha means fewer false positives and more
  abstentions.

References: Angelopoulos & Bates (2021); dual-threshold conformal risk control
for graph anomaly detection (CUR-GAD, 2026).

## 6. Triage

Raw risk is the wrong queue order. A review at 0.99 with a hard duplicate is
easy; a review at 0.74 with three disagreeing families and missing context is
where a human changes the outcome. Triage combines:

```
priority = 0.30 × boundary(score, holdThreshold)
         + 0.20 × binaryEntropy(score)
         + 0.20 × familyDisagreement
         + 0.15 × (1 - dataCompleteness)
         + 0.15 × conformalAbstain
         + 0.50 × safetyRouted
```

`boundary` is a Gaussian kernel around the policy `hold` threshold (σ = 0.09).
`familyDisagreement` is the normalized gap between the top two family scores
scaled by the top score. Bands: `urgent ≥ 0.72` or safety, `review ≥ 0.50`,
`watch ≥ 0.30`, otherwise `routine`. Every band carries machine-readable
reasons (`NEAR_DECISION_BOUNDARY`, `FAMILIES_DISAGREE`, `CONFORMAL_ABSTAIN`,
`INCOMPLETE_CONTEXT`, `SAFETY_ROUTED`, `MODEL_UNCERTAIN`).

## 7. Drift monitoring

For each feature with reference quantiles in the artifact:
- **PSI** over equal-mass quantile bins. Standard thresholds: `<0.10` stable,
  `0.10–0.25` moderate, `>0.25` major.
- **KS** approximated as the maximum CDF gap at the quantile edges.
- **Direction** from the difference between current and reference means.

`auditFeatureDrift()` / `audit_feature_drift()` return a health flag, maximum
PSI/KS, and the top alerts. The console exposes it at `/api/model/drift`;
operators should recalibrate when major drift persists.

## 8. Evasion robustness

Normalization already strips zero-width characters, maps Latin-disguised
homoglyphs, and masks contacts. The evasion layer measures the _attempt_ even
when cleaned text no longer matches anything:
- zero-width and bidi control counts,
- homoglyph and mixed-script tokens,
- leetspeak substitutions (`pr0duct`, `b357`, `4m4z1ng`),
- letter-spaced words (`g r e a t`),
- repeated-character elongation and punctuation noise.

The composite score is capped at 1. It feeds `text.evasionScore` and, at
`≥ 0.4`, the `TEXT_EVASION_ATTEMPT` signal (severity `0.3 + 0.55×score`,
confidence 0.72). Model numbers (`mp3`, `12mm`, `2024`) are deliberately
excluded from the leetspeak heuristic.

## 9. Evaluation

Reproduce:

```bash
cd backend
python scripts/inspect_types.py --per-type 8   # reason-code coverage gate
python scripts/train.py --quick                # ~1 minute smoke run
python scripts/train.py                        # full 32k / 4.5k / 4.5k
```

Artifacts:

| File                                               | Contents                                                                           |
| -------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `backend/app/model/artifacts/revlyra-risk-v3.json` | weights, trees, stack diagnostics, calibration, feature stats, evidence, conformal |
| `...revlyra-risk-v3.evaluation.json`               | held-out metrics, curves, per-type recall, hard slice, conformal diagnostics       |
| `...revlyra-risk-v3.training.json`                 | feature importance, candidates, recipe, environment                                |
| `...revlyra-calibration.json`                      | hand-tuned fallback evidence + conformal                                           |
| `packages/core/src/model/trained.json`             | default TypeScript artifact (same trained model)                                   |
| `packages/core/src/model/calibration.json`         | fallback-runtime evidence + conformal                                              |

Current held-out result (synthetic, 4,500 cases):

| Metric    |  Union | Fallback |
| --------- | -----: | -------: |
| F1        | 0.9925 |   0.8181 |
| Recall    | 0.9900 |   0.7091 |
| Precision | 0.9950 |   0.9665 |
| FPR       | 0.0040 |   0.0196 |
| ROC-AUC   | 0.9996 |   0.8921 |
| PR-AUC    | 0.9992 |   0.9085 |
| ECE       | 0.0016 |   0.1575 |

Engine at 0.75: F1 0.9868, recall 0.9749, precision 0.9990, FPR 0.08%.
Hard-attack recall (obfuscated, generated-style, paraphrase): 1.0 on 243 cases.

The eval gate is deliberately stricter than raw accuracy: every fixture type
must emit its expected reason code (≥90% match), safety reports must route and
never auto-remove, and the engine must beat the fallback on F1 at the same
threshold.

### Cross-runtime parity

The same trained artifact ships to both runtimes. A parity harness checks that
feature extraction and scoring agree:

```bash
node research/parity/dump-corpus-ts.mjs
cd backend && python ../research/parity/dump_corpus_py.py && cd ..
node research/parity/compare-corpus.mjs
```

The current run covers 149 synthetic cases: **zero cases with a score delta
above 0.05**. Features that are deliberately excluded from training
(`temp.submittedAgeDays`, `meta.languageConfidence`) may still differ; they do
not enter the model. A four-case feature diff report is also available via
`dump-ts.mjs`, `dump_py.py`, and `compare.mjs`.

## 10. What is proprietary here

The individual techniques are published; the composition is Revlyra-specific.
Five pieces are worth naming because they recur across the codebase:
1. **Revlyra Evidence Fusion (REF).** Detector families keep a policy prior,
   but the fused score also receives learned per-code LLRs with hard shrinkage
   and confidence weighting. This preserves the auditability of family weights
   while letting labelled data correct them.
2. **Worst-case union ensemble.** The logistic and tree bases are unioned with
   `max`, then calibrated. This is deliberately conservative: a pattern caught
   by either base cannot be lost by the ensemble, and threshold tuning controls
   the false-positive budget.
3. **Dual-gate risk control.** A review must pass both the point-score policy
   and the conformal prediction set before any automatic removal. The second
   gate is distribution-free and can only make the system more conservative.
4. **Information-value triage.** The human queue is ordered by expected decision
   value (boundary, entropy, disagreement, abstention, safety), not by risk
   alone. This is what makes abstention operationally useful instead of just a
   reported statistic.
5. **Parity-first artifacts.** Weights, tree ensembles, calibration knots,
   evidence LLRs, feature quantiles, and conformal scores live in one portable
   JSON artifact consumed identically by TypeScript and Python. A model can be
   trained in Python and served at the edge in Node without a translation layer.

## 11. Research forward

Directions we are evaluating next, in rough order of expected value:
- **Group-conditional (Mondrian) conformal** by language, category, and account
  age, so coverage holds for subgroups rather than only on average.
- **Graph contrastive / GNN scoring** over the heterogeneous campaign graph,
  replacing hand-built label propagation for dense rings.
- **Cross-encoder semantic duplicate detection** for paraphrases that share no
  n-grams, without a hosted model.
- **LLM-assisted adjudication** of a small, high-uncertainty slice, with the
  same injection sanitization and human-final authority.
- **Active learning** from appeal outcomes to refine per-code LLRs and triage
  weights with reviewer-disjoint validation.

## 12. Research basis

Detection design:
- Yelp's behavioural filter; burstiness and co-bursting; FRAUDAR dense-block
  detection; review graphs and label propagation; psycholinguistic deception
  features; perceptual hashing.
- FTC 16 CFR §465 Consumer Review Rule; EU Digital Services Act Arts. 15–17,
  20, 24; UK DMCCA.

Statistical and ML techniques:
- V. Angelopoulos & S. Bates, _A Gentle Introduction to Conformal Prediction
  and Distribution-Free Uncertainty Quantification_, arXiv:2107.07511.
- _CUR-GAD: Calibrated Uncertainty and Risk Control for Graph Anomaly
  Detection_ (2026), dual-threshold conformal risk control.
  <https://www.tdcommons.org/cgi/viewcontent.cgi?article=9241&context=dpubs_series>
- _Learned Label Aggregation for Weak Supervision_ (2022), label aggregation
  over noisy labeling functions. <https://arxiv.org/html/2207.13545v1>
- M. Liu & M. Poesio, _Exploring the Usage of Knowledge Graphs in Identifying
  Human and LLM-Generated Fake Reviews_, RANLP 2025.
  <https://aclanthology.org/2025.ranlp-1.78/>
- L. Caruccio et al., _Identifying fake reviews for refund purposes: evaluating
  a transfer-learning model against emerging LLMs_, Engineering Applications of
  Artificial Intelligence (2025). <https://doi.org/10.1016/j.engappai.2025.112448>
- _Architecture of Digital Trust_ (distributional transparency, LLM supply
  shock, off-platform broker economics, 2024–2026 regulatory wave).

## 11. What this engine does not do

- It does not prove fraud. A high score is a calibrated risk signal.
- It does not replace reviewer-disjoint validation on your own traffic.
- Conformal guarantees assume exchangeability; drift breaks them.
- Tree ensembles improve interactions but are less transparent than a linear
  model; the linear component remains exactly explainable.
- Synthetic metrics are a regression gate, not a production claim.

See [LIMITATIONS.md](LIMITATIONS.md) for the full list.
