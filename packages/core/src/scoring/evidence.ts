import type { EvidenceArtifact, EvidenceContribution, Signal } from '../types';

/**
 * Learned evidence fusion.
 *
 * Every detector emits reason codes with a severity and confidence. Instead of
 * hand-weighting only the signal *family*, we learn a per-code log-likelihood
 * ratio (LLR) from labelled data:
 *
 *   LLR(code) = log P(code | manipulation) - log P(code | clean)
 *
 * computed with Beta(1,1) smoothing so rare codes shrink toward zero instead
 * of producing unbounded weights. At inference the LLRs are weighted by the
 * detector's own confidence and summed in log-odds space, then blended with
 * the family fusion by `policy.evidenceWeight`.
 *
 * The idea is the classical Naive-Bayes evidence combination used by
 * data-programming label models (Ratner et al., Snorkel), with hard
 * shrinkage for low-support codes. It is deliberately capped so a single
 * aggressive detector cannot dominate the ensemble.
 */

export const EVIDENCE_LLR_MIN = -2;
export const EVIDENCE_LLR_MAX = 5;
export const EVIDENCE_TOTAL_MIN = -3;
export const EVIDENCE_TOTAL_MAX = 6;

/** Codes that route work rather than score risk; excluded from evidence. */
const NON_SCORING_CODES = new Set(['SAFETY_REVIEW', 'DETECTOR_ERROR', 'TEXT_PROMPT_INJECTION']);

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function evidenceContributionFor(
  signal: Signal,
  artifact: EvidenceArtifact | undefined,
): EvidenceContribution | undefined {
  if (!artifact) return undefined;
  if (NON_SCORING_CODES.has(signal.code)) return undefined;
  const stat = artifact.codes[signal.code];
  if (!stat) return undefined;
  const llr = clamp(stat.llr, EVIDENCE_LLR_MIN, EVIDENCE_LLR_MAX);
  const hardBoost = signal.hard === true ? 1.25 : 1;
  const weight = clamp(signal.confidence, 0, 1) * hardBoost;
  return {
    code: signal.code,
    family: signal.family,
    llr: Number(llr.toFixed(4)),
    weight: Number(weight.toFixed(4)),
    contribution: Number((llr * weight).toFixed(4)),
  };
}

export function evidenceLogit(
  signals: Signal[],
  artifact: EvidenceArtifact | undefined,
): { logit: number; contributions: EvidenceContribution[] } {
  if (!artifact) return { logit: 0, contributions: [] };
  const contributions: EvidenceContribution[] = [];
  let total = 0;
  for (const signal of signals) {
    const contribution = evidenceContributionFor(signal, artifact);
    if (!contribution) continue;
    contributions.push(contribution);
    total += contribution.contribution;
  }
  contributions.sort((a, b) => b.contribution - a.contribution);
  return {
    logit: Number(clamp(total, EVIDENCE_TOTAL_MIN, EVIDENCE_TOTAL_MAX).toFixed(4)),
    contributions,
  };
}

/**
 * Fit per-code LLRs from binary labels and observed reason codes.
 *
 * `observations` should be one entry per labelled review containing the codes
 * it emitted. Smoothing is Beta(1,1); support below `minSupport` is ignored.
 */
export function fitEvidenceArtifact(
  observations: Array<{ codes: string[]; label: number }>,
  options: { version?: string; prior?: number; minSupport?: number } = {},
): EvidenceArtifact {
  const minSupport = options.minSupport ?? 25;
  const positives = observations.filter((entry) => entry.label === 1).length;
  const negatives = observations.length - positives;
  const prior =
    options.prior ?? (positives > 0 && negatives > 0 ? Math.log(positives / negatives) : 0);

  const counts = new Map<string, { positives: number; negatives: number }>();
  for (const observation of observations) {
    for (const code of new Set(observation.codes)) {
      const bucket = counts.get(code) ?? { positives: 0, negatives: 0 };
      if (observation.label === 1) bucket.positives += 1;
      else bucket.negatives += 1;
      counts.set(code, bucket);
    }
  }

  const codes: EvidenceArtifact['codes'] = {};
  for (const [code, bucket] of counts) {
    const support = bucket.positives + bucket.negatives;
    if (support < minSupport) continue;
    const withCode = (bucket.positives + 1) / (positives + 2);
    const withoutCode = (bucket.negatives + 1) / (negatives + 2);
    const llr = Math.log(withCode / withoutCode);
    codes[code] = {
      llr: Number(clamp(llr, EVIDENCE_LLR_MIN, EVIDENCE_LLR_MAX).toFixed(4)),
      support,
      precision: Number(((bucket.positives + 1) / (support + 2)).toFixed(4)),
    };
  }

  return {
    version: options.version ?? 'evidence-v1',
    prior: Number(prior.toFixed(4)),
    codes,
  };
}
