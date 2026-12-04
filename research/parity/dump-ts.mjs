import { readFileSync, writeFileSync } from 'node:fs';
import { analyzeReview, extractFeatures, normalizeReview } from '../../packages/core/dist/index.js';

const cases = JSON.parse(readFileSync(new URL('./cases.json', import.meta.url)));
const out = cases.map((entry) => {
  const normalized = normalizeReview(entry.review);
  const features = extractFeatures(entry.review, normalized, entry.context);
  const result = analyzeReview(entry.review, entry.context);
  return {
    name: entry.name,
    features,
    modelScore: result.modelScore,
    score: result.score,
  };
});
writeFileSync(new URL('./ts.json', import.meta.url), JSON.stringify(out, null, 2));
console.log(`wrote ${out.length} TS cases`);
