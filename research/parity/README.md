# Cross-runtime parity harness

The same model artifact is served by the TypeScript core and the Python
backend. This directory checks that both runtimes extract features and score
reviews consistently.

## Files

| File                                           | Purpose                                                                      |
| ---------------------------------------------- | ---------------------------------------------------------------------------- |
| `cases.json`                                   | Four hand-written feature-parity cases (genuine, duplicate, evasion, media). |
| `dump-ts.mjs` / `dump_py.py`                   | Emit features, model score, and final score for those cases.                 |
| `compare.mjs`                                  | Diff the two outputs and print large feature differences.                    |
| `dump-corpus-ts.mjs` / `dump_corpus_py.py`     | Emit features and scores for 149 synthetic corpus cases.                     |
| `compare-corpus.mjs`                           | Aggregate feature diffs and count score deltas above 0.05.                   |
| `recall_py.py`                                 | Per-attack recall for the Python runtime on the research corpus.             |
| `inspect_misses.py`                            | Show signals and hand-model scores for trained-model misses.                 |
| `blend_eval.py`, `base_eval.py`, `max_eval.py` | Offline comparisons of stack/blend/union options.                            |

## Run

```bash
pnpm build
node research/parity/dump-corpus-ts.mjs
cd backend && python ../research/parity/dump_corpus_py.py && cd ..
node research/parity/compare-corpus.mjs
```

Latest run: **149 cases, 0 cases with a score delta above 0.05**. Feature
differences are limited to deliberately excluded fields
(`temp.submittedAgeDays`, `meta.languageConfidence`) and tiny tokenization
differences that do not change the model result.

## Regression policy

- A new score delta above 0.05 on the parity corpus is a release blocker.
- Features used by the model must exist with the same name and semantics in
  both runtimes.
- Features that cannot be made deterministic across runtimes are excluded from
  training and documented in `backend/scripts/train.py`.
