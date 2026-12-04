# Research and evaluation

This directory contains offline evaluation tooling. It is not shipped in the npm
packages.

## Synthetic evaluation

```bash
pnpm build   # core dist is required
pnpm eval
pnpm eval:json
```

`research/synthetic/generator.mjs` builds a deterministic corpus with:
- exact duplicate pairs across accounts
- near-duplicate pairs
- a 5-account × 3-item campaign with synchronized timing
- a 35-review/24h burst against a 1/day baseline
- reused images across accounts
- a 10-review five-star rating bomb against a 50-review baseline
- prompt-injection, conditional-incentive, suppression, and insider cases
- leetspeak, letter-spaced, and bidi-control evasion cases
- 200 clean reviews with established reviewers, including safety reports

`research/eval/run.mjs` reports precision, recall, F1, false-positive rate,
ROC-AUC, PR-AUC, and per-attack recall. The gate requires recall ≥ 0.85,
F1 ≥ 0.85, and FPR ≤ 3% at score ≥ 0.75, plus expected reason codes for the
detector classes above (including `TEXT_EVASION_ATTEMPT`) and safety routing
with zero auto-removals.

**These numbers are synthetic.** The attacks are deliberately detectable and
share fingerprints/timing/network context. Do not present them as real-world
accuracy. For real evaluation, use reviewer-disjoint splits from YelpCHI, Ott et
al., Salminen et al., and your own labeled data; see
[docs/DETECTORS.md](../docs/DETECTORS.md#research-basis).

## Cross-runtime parity

`research/parity/` checks that the TypeScript and Python runtimes extract the
same features and produce the same scores from the shared trained artifact:

```bash
pnpm build
node research/parity/dump-corpus-ts.mjs
cd backend && python ../research/parity/dump_corpus_py.py && cd ..
node research/parity/compare-corpus.mjs
```

Latest: 149 cases, zero score deltas above 0.05. See
[parity/README.md](parity/README.md).

## Adding an attack

1. Add a generator function returning `{ review, context, fake, attack }`.
2. Keep originals clean (normal reviewer history) so false positives measure the
   detector, not the fixture.
3. Add the attack to `generateSyntheticCorpus`.
4. Tighten the gate only after measuring on real labels.
