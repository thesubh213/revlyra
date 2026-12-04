import type { AnalysisResult, SignalFamily, TriageResult } from '../types';

/**
 * Human-review triage.
 *
 * A high score is not the only reason a review needs a human. Reviews near the
 * decision boundary, reviews where signal families disagree, and reviews whose
 * conformal prediction set is inconclusive are the ones where an automatic
 * decision is most likely to be wrong. This module ranks the queue by
 * *information value* rather than raw risk, so moderator time goes where it
 * changes an outcome.
 */

export interface TriageOptions {
  /** Score at which the policy holds a review for human review. */
  holdThreshold?: number;
  /** Weight for proximity to the decision boundary. */
  boundaryWeight?: number;
  /** Weight for model uncertainty (binary entropy of the score). */
  uncertaintyWeight?: number;
  /** Weight for cross-family disagreement. */
  disagreementWeight?: number;
  /** Weight for missing context. */
  incompletenessWeight?: number;
  /** Extra priority for safety-routed reviews. */
  safetyBoost?: number;
  /** Extra priority when the conformal set contains both labels. */
  abstainBoost?: number;
}

function clamp(value: number, min = 0, max = 1): number {
  return Math.min(max, Math.max(min, value));
}

export function binaryEntropy(probability: number): number {
  const p = clamp(probability, 1e-9, 1 - 1e-9);
  return -(p * Math.log2(p) + (1 - p) * Math.log2(1 - p));
}

function familyDisagreement(familyScores: Record<SignalFamily, number>): number {
  const values = Object.values(familyScores)
    .map((value) => (Number.isFinite(value) ? value : 0))
    .sort((a, b) => b - a);
  if (values.length < 2) return 0;
  const top = values[0] ?? 0;
  const second = values[1] ?? 0;
  if (top <= 0) return 0;
  return clamp((top - second) / top) * clamp(top / 0.5);
}

export function triageAnalysis(
  result: Pick<
    AnalysisResult,
    'score' | 'familyScores' | 'dataCompleteness' | 'safety' | 'conformal'
  >,
  options: TriageOptions = {},
): TriageResult {
  const hold = options.holdThreshold ?? 0.75;
  const score = clamp(result.score);
  const distance = Math.abs(score - hold);
  const sigma = 0.09;
  const nearBoundary = distance <= 0.12;
  const boundary = Math.exp(-(distance * distance) / (2 * sigma * sigma));
  const uncertainty = binaryEntropy(score) / 1;
  const disagreement = familyDisagreement(result.familyScores);
  const incompleteness = 1 - clamp(result.dataCompleteness);
  const abstain = result.conformal?.abstain === true;
  const safety = result.safety?.routed === true;

  const raw =
    (options.boundaryWeight ?? 0.3) * boundary +
    (options.uncertaintyWeight ?? 0.2) * clamp(uncertainty) +
    (options.disagreementWeight ?? 0.2) * disagreement +
    (options.incompletenessWeight ?? 0.15) * incompleteness +
    (options.abstainBoost ?? 0.15) * (abstain ? 1 : 0) +
    (options.safetyBoost ?? 0.5) * (safety ? 1 : 0);

  const priority = Number(clamp(raw).toFixed(4));
  const band: TriageResult['band'] =
    safety || priority >= 0.72
      ? 'urgent'
      : priority >= 0.5
        ? 'review'
        : priority >= 0.3
          ? 'watch'
          : 'routine';

  const reasons: string[] = [];
  if (safety) reasons.push('SAFETY_ROUTED');
  if (abstain) reasons.push('CONFORMAL_ABSTAIN');
  if (nearBoundary) reasons.push('NEAR_DECISION_BOUNDARY');
  if (disagreement >= 0.5) reasons.push('FAMILIES_DISAGREE');
  if (incompleteness >= 0.4) reasons.push('INCOMPLETE_CONTEXT');
  if (clamp(uncertainty) >= 0.85 && !nearBoundary) reasons.push('MODEL_UNCERTAIN');

  return {
    priority,
    band,
    reasons,
    nearBoundary,
    uncertainty: Number(clamp(uncertainty).toFixed(4)),
    familyDisagreement: Number(disagreement.toFixed(4)),
  };
}

/** Sort analyses by triage priority (highest first), stable by score. */
export function rankForReview<
  T extends Pick<
    AnalysisResult,
    'score' | 'familyScores' | 'dataCompleteness' | 'safety' | 'conformal'
  >,
>(analyses: T[], options: TriageOptions = {}): Array<{ analysis: T; triage: TriageResult }> {
  return analyses
    .map((analysis) => ({ analysis, triage: triageAnalysis(analysis, options) }))
    .sort((a, b) => b.triage.priority - a.triage.priority || b.analysis.score - a.analysis.score);
}
