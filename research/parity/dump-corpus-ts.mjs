import { writeFileSync } from 'node:fs';
import { analyzeReview, extractFeatures, normalizeReview } from '../../packages/core/dist/index.js';
import { generateSyntheticCorpus } from '../synthetic/generator.mjs';

const cases = generateSyntheticCorpus({ cleanCount: 40 }).map((entry) => ({
  name: entry.review.id,
  attack: entry.attack,
  fake: entry.fake,
  review: entry.review,
  context: entry.context,
}));
writeFileSync(new URL('./corpus-cases.json', import.meta.url), JSON.stringify(cases));

const features = cases.map((entry) => {
  const result = analyzeReview(entry.review, entry.context);
  return {
    name: entry.name,
    features: extractFeatures(entry.review, normalizeReview(entry.review), entry.context),
    modelScore: result.modelScore,
    score: result.score,
    decision: result.decision,
  };
});
writeFileSync(new URL('./corpus-ts.json', import.meta.url), JSON.stringify(features));
console.log(`wrote ${cases.length} TS corpus cases`);
