import type { ConformalArtifact, ConformalResult } from '../types';

/**
 * Split conformal risk control for review integrity.
 *
 * The calibration corpus is split into two labelled piles: clean reviews and
 * attacks. For a new review we compute two empirical p-values:
 *
 *   pClean       = (1 + #{clean calibration score >= s}) / (nClean + 1)
 *   pManipulation = (1 + #{attack calibration score <= s}) / (nAttack + 1)
 *
 * A label is kept in the prediction set when its p-value is greater than
 * alpha. Excluding `clean` therefore happens with probability at most alpha
 * on exchangeable clean reviews, which bounds the false-positive rate without
 * assuming a particular score distribution. When both labels survive the test
 * is inconclusive and the review is marked for human review rather than
 * auto-removal.
 *
 * Reference: Angelopoulos & Bates, "A Gentle Introduction to Conformal
 * Prediction and Distribution-Free Uncertainty Quantification" (2021);
 * dual-threshold conformal risk control as used in graph anomaly detection
 * (CUR-GAD, 2026).
 */

export interface ConformalOptions {
  alpha?: number;
  minCalibrationSize?: number;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function sortedCopy(values: number[]): number[] {
  return values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b);
}

/** Empirical survival function with the +1 correction. */
export function conformalPClean(score: number, cleanScores: number[]): number {
  if (cleanScores.length === 0) return 1;
  let atLeast = 0;
  for (const value of cleanScores) {
    if (value >= score) atLeast += 1;
  }
  return (1 + atLeast) / (cleanScores.length + 1);
}

/** Empirical CDF with the +1 correction (lower scores are safer). */
export function conformalPManipulation(score: number, attackScores: number[]): number {
  if (attackScores.length === 0) return 1;
  let atMost = 0;
  for (const value of attackScores) {
    if (value <= score) atMost += 1;
  }
  return (1 + atMost) / (attackScores.length + 1);
}

export function conformalEvaluate(
  score: number,
  artifact: ConformalArtifact | undefined,
  options: ConformalOptions = {},
): ConformalResult | undefined {
  if (!artifact) return undefined;
  const alpha = clamp(options.alpha ?? artifact.alpha ?? 0.1, 0.001, 0.5);
  const minimum = options.minCalibrationSize ?? 50;
  if (artifact.calibrationSize < minimum) return undefined;

  const clean = sortedCopy(artifact.cleanScores);
  const attacks = sortedCopy(artifact.attackScores);
  if (clean.length === 0 || attacks.length === 0) return undefined;

  const pClean = conformalPClean(score, clean);
  const pManipulation = conformalPManipulation(score, attacks);
  const predictionSet: Array<'clean' | 'manipulation'> = [];
  if (pClean > alpha) predictionSet.push('clean');
  if (pManipulation > alpha) predictionSet.push('manipulation');

  return {
    alpha,
    pClean: Number(pClean.toFixed(6)),
    pManipulation: Number(pManipulation.toFixed(6)),
    predictionSet,
    abstain: predictionSet.length === 2,
    calibrationSize: artifact.calibrationSize,
    version: artifact.version,
  };
}

/**
 * True when the conformal test cannot rule out `clean`, i.e. the review is
 * statistically indistinguishable from the clean calibration pile at `alpha`.
 */
export function conformalCannotRejectClean(
  result: ConformalResult | undefined,
  alpha: number,
): boolean {
  if (!result) return false;
  return result.pClean > alpha;
}

/** Downsample a sorted score list to at most `limit` evenly spaced quantiles. */
export function downsampleScores(scores: number[], limit = 1001): number[] {
  const sorted = sortedCopy(scores);
  if (sorted.length <= limit) return sorted;
  const out: number[] = [];
  for (let index = 0; index < limit; index += 1) {
    const position = Math.round((index / (limit - 1)) * (sorted.length - 1));
    out.push(sorted[position]!);
  }
  return out;
}

/** Quantile with linear interpolation on a sorted array. */
export function quantile(sorted: number[], probability: number): number {
  if (sorted.length === 0) return 0;
  const p = clamp(probability, 0, 1);
  const position = p * (sorted.length - 1);
  const lower = Math.floor(position);
  const upper = Math.ceil(position);
  if (lower === upper) return sorted[lower]!;
  const weight = position - lower;
  return sorted[lower]! * (1 - weight) + sorted[upper]! * weight;
}
