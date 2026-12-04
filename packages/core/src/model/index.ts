import type {
  FeatureContribution,
  FeatureSet,
  FeatureStat,
  ModelArtifact,
  TreeEnsemble,
} from '../types';
import baseline from './baseline.json';
import calibration from './calibration.json';
import trained from './trained.json';

export * from './monitor';

const generated = calibration as Pick<ModelArtifact, 'evidence' | 'featureStats' | 'conformal'>;

/**
 * Hand-tuned linear fallback, kept for audits and for tenants that pin an
 * artifact. It is not the default runtime model anymore.
 */
export const HAND_TUNED_MODEL: ModelArtifact = {
  ...(baseline as ModelArtifact),
  evidence: generated.evidence,
  featureStats: generated.featureStats,
  conformal: generated.conformal,
};

/**
 * Default runtime model: the same stacked logistic + gradient-boosted artifact
 * trained by `backend/scripts/train.py` and used by the Python service.
 */
export const BASELINE_MODEL: ModelArtifact = trained as ModelArtifact;

export function resolveModel(input?: ModelArtifact): ModelArtifact {
  return input ?? BASELINE_MODEL;
}

export function sigmoid(value: number): number {
  if (value >= 0) {
    const z = Math.exp(-value);
    return 1 / (1 + z);
  }
  const z = Math.exp(value);
  return z / (1 + z);
}

export function logit(probability: number): number {
  const clamped = Math.min(1 - 1e-9, Math.max(1e-9, probability));
  return Math.log(clamped / (1 - clamped));
}

export function evaluateTree(tree: TreeEnsemble['trees'][number], values: number[]): number {
  if (tree.length === 0) return 0;
  let nodeIndex = 0;
  // Bound the walk so malformed artifacts cannot loop forever.
  for (let step = 0; step < 1024; step += 1) {
    const node = tree[nodeIndex];
    if (!node) return 0;
    if (node.feature < 0) return node.value;
    const featureValue = values[node.feature] ?? 0;
    nodeIndex = featureValue <= node.threshold ? node.left : node.right;
    if (nodeIndex < 0 || nodeIndex >= tree.length) return 0;
  }
  return 0;
}

export function scoreTreeEnsemble(features: FeatureSet, ensemble: TreeEnsemble): number {
  const values = ensemble.features.map((name) => {
    const value = features[name];
    return value === undefined || !Number.isFinite(value) ? 0 : value;
  });
  let raw = ensemble.init;
  for (const tree of ensemble.trees) {
    raw += ensemble.learningRate * evaluateTree(tree, values);
  }
  return sigmoid(raw);
}

export function scoreLinear(features: FeatureSet, model: ModelArtifact): number {
  let value = model.intercept;
  for (const [name, weight] of Object.entries(model.weights)) {
    const feature = features[name];
    if (feature === undefined || !Number.isFinite(feature)) continue;
    value += weight * feature;
  }
  return sigmoid(value);
}

export function scoreModel(features: FeatureSet, model: ModelArtifact): number {
  if (model.kind === 'tree-ensemble' && model.trees) {
    return scoreTreeEnsemble(features, model.trees);
  }
  if (model.kind === 'max-ensemble' && model.trees) {
    return Math.max(scoreLinear(features, model), scoreTreeEnsemble(features, model.trees));
  }
  if (model.kind === 'stack' && model.trees && model.stack) {
    const linear = scoreLinear(features, model);
    const tree = scoreTreeEnsemble(features, model.trees);
    const stacked =
      model.stack.intercept +
      model.stack.linearWeight * logit(linear) +
      model.stack.treeWeight * logit(tree);
    return sigmoid(stacked);
  }
  return scoreLinear(features, model);
}

export function calibrate(probability: number, model: ModelArtifact): number {
  if (model.calibration.kind === 'identity' || !model.calibration.knots?.length) {
    return probability;
  }
  const knots = [...model.calibration.knots].sort((a, b) => a.x - b.x);
  if (probability <= (knots[0]?.x ?? 0)) return knots[0]?.y ?? probability;
  const last = knots[knots.length - 1]!;
  if (probability >= last.x) return last.y;
  for (let i = 1; i < knots.length; i += 1) {
    const left = knots[i - 1]!;
    const right = knots[i]!;
    if (probability <= right.x) {
      const span = right.x - left.x;
      if (span <= 0) return right.y;
      const t = (probability - left.x) / span;
      return left.y + t * (right.y - left.y);
    }
  }
  return probability;
}

/**
 * Exact additive contributions for a linear model, or the linear part of a
 * stacked model. Values are centred on the training mean when available so
 * positive contributions always push risk up.
 */
export function featureContributions(
  features: FeatureSet,
  model: ModelArtifact,
  limit = 8,
): FeatureContribution[] {
  const stats: Record<string, FeatureStat> = model.featureStats ?? {};
  const contributions: FeatureContribution[] = [];
  for (const [feature, weight] of Object.entries(model.weights)) {
    const value = features[feature];
    if (value === undefined || !Number.isFinite(value) || weight === 0) continue;
    const mean = stats[feature]?.mean ?? 0;
    const contribution = weight * (value - mean);
    if (!Number.isFinite(contribution)) continue;
    contributions.push({
      feature,
      value: Number(value.toFixed(6)),
      weight: Number(weight.toFixed(6)),
      mean: Number(mean.toFixed(6)),
      contribution: Number(contribution.toFixed(6)),
      direction: contribution >= 0 ? 'risk' : 'protective',
    });
  }
  contributions.sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
  return contributions.slice(0, limit);
}
