import { describe, expect, it } from 'vitest';
import type {
  ConformalArtifact,
  EvidenceArtifact,
  FeatureStat,
  ModelArtifact,
  Signal,
  TreeEnsemble,
} from '../src';
import {
  auditFeatureDrift,
  conformalEvaluate,
  evidenceLogit,
  featureContributions,
  fitEvidenceArtifact,
  populationStabilityIndex,
  scoreModel,
  scoreTreeEnsemble,
  triageAnalysis,
} from '../src';

const cleanScores = Array.from({ length: 100 }, (_, index) => index / 200);
const attackScores = Array.from({ length: 100 }, (_, index) => 0.5 + index / 200);

const conformalArtifact: ConformalArtifact = {
  version: 'conformal-test',
  alpha: 0.05,
  targetFpr: 0.05,
  calibrationSize: 200,
  cleanQuantile: 0.475,
  attackQuantile: 0.55,
  cleanScores,
  attackScores,
};

const signal = (code: string, family: Signal['family'], confidence = 0.9): Signal => ({
  code,
  family,
  severity: 0.8,
  confidence,
  evidence: {},
  explanation: 'test',
});

describe('split conformal risk control', () => {
  it('excludes clean for a high-risk score', () => {
    const result = conformalEvaluate(0.9, conformalArtifact)!;
    expect(result.predictionSet).toEqual(['manipulation']);
    expect(result.pClean).toBeLessThanOrEqual(result.alpha);
    expect(result.abstain).toBe(false);
  });

  it('keeps clean and excludes manipulation for a low-risk score', () => {
    const result = conformalEvaluate(0.1, conformalArtifact)!;
    expect(result.predictionSet).toEqual(['clean']);
    expect(result.pManipulation).toBeLessThanOrEqual(result.alpha);
  });

  it('abstains when the calibration classes overlap', () => {
    const overlapping: ConformalArtifact = {
      ...conformalArtifact,
      cleanScores: Array.from({ length: 100 }, (_, index) => index / 100),
      attackScores: Array.from({ length: 100 }, (_, index) => index / 100),
    };
    const result = conformalEvaluate(0.5, overlapping)!;
    expect(result.predictionSet).toHaveLength(2);
    expect(result.abstain).toBe(true);
  });

  it('returns undefined for missing or undersized calibration data', () => {
    expect(conformalEvaluate(0.5, undefined)).toBeUndefined();
    expect(conformalEvaluate(0.5, { ...conformalArtifact, calibrationSize: 10 })).toBeUndefined();
  });
});

describe('learned evidence fusion', () => {
  const observations = [
    ...Array.from({ length: 60 }, () => ({
      codes: ['TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT'],
      label: 1,
    })),
    ...Array.from({ length: 40 }, () => ({ codes: ['TEXT_GENERIC'], label: 0 })),
    ...Array.from({ length: 5 }, () => ({ codes: ['TEXT_EVASION_ATTEMPT'], label: 1 })),
  ];

  it('learns positive and negative log-likelihood ratios with shrinkage', () => {
    const artifact = fitEvidenceArtifact(observations, { minSupport: 10 });
    expect(artifact.codes.TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT?.llr).toBeGreaterThan(0);
    expect(artifact.codes.TEXT_GENERIC?.llr).toBeLessThan(0);
    expect(artifact.codes.TEXT_EVASION_ATTEMPT).toBeUndefined();
    expect(artifact.codes.TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT?.support).toBe(60);
  });

  it('weights evidence by detector confidence and caps the total', () => {
    const artifact: EvidenceArtifact = {
      version: 'evidence-test',
      prior: 0,
      codes: {
        TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT: { llr: 2, support: 100, precision: 0.99 },
        TEXT_GENERIC: { llr: -1, support: 100, precision: 0.2 },
      },
    };
    const result = evidenceLogit(
      [
        signal('TEXT_EXACT_DUPLICATE_CROSS_ACCOUNT', 'content', 0.9),
        signal('TEXT_GENERIC', 'content', 0.5),
      ],
      artifact,
    );
    expect(result.logit).toBeCloseTo(2 * 0.9 - 1 * 0.5, 5);
    expect(result.contributions).toHaveLength(2);
    expect(evidenceLogit([], artifact).logit).toBe(0);
    expect(evidenceLogit([signal('UNKNOWN', 'content')], artifact).logit).toBe(0);
  });
});

describe('triage', () => {
  const base = {
    familyScores: {
      content: 0.2,
      behaviour: 0.1,
      temporal: 0,
      media: 0,
      network: 0,
      graph: 0,
      rating: 0,
      policy: 0,
    },
    dataCompleteness: 0.9,
  };

  it('prioritises reviews near the decision boundary', () => {
    const near = triageAnalysis({ ...base, score: 0.75 });
    const far = triageAnalysis({ ...base, score: 0.2 });
    expect(near.priority).toBeGreaterThan(far.priority);
    expect(near.nearBoundary).toBe(true);
    expect(near.reasons).toContain('NEAR_DECISION_BOUNDARY');
  });

  it('marks safety-routed reviews urgent', () => {
    const result = triageAnalysis({
      ...base,
      score: 0.5,
      safety: { routed: true, categories: ['assault'], styleSuppressed: true },
    });
    expect(result.band).toBe('urgent');
    expect(result.reasons).toContain('SAFETY_ROUTED');
  });

  it('explains conformal abstention', () => {
    const result = triageAnalysis({
      ...base,
      score: 0.5,
      conformal: {
        alpha: 0.05,
        pClean: 0.2,
        pManipulation: 0.2,
        predictionSet: ['clean', 'manipulation'],
        abstain: true,
        calibrationSize: 200,
        version: 'test',
      },
    });
    expect(result.reasons).toContain('CONFORMAL_ABSTAIN');
  });
});

describe('drift monitoring', () => {
  const reference: Record<string, FeatureStat> = {
    'text.specificity': {
      mean: 0.5,
      scale: 0.2,
      quantiles: Array.from({ length: 11 }, (_, index) => index / 10),
    },
  };

  it('reports no drift for a matching distribution', () => {
    const batch = Array.from({ length: 100 }, (_, index) => ({
      'text.specificity': index / 100,
    }));
    const report = auditFeatureDrift(batch, reference);
    expect(report.healthy).toBe(true);
    expect(report.maxPsi).toBeLessThan(0.05);
  });

  it('flags a shifted distribution', () => {
    const batch = Array.from({ length: 100 }, () => ({ 'text.specificity': 2 }));
    const report = auditFeatureDrift(batch, reference);
    expect(report.healthy).toBe(false);
    expect(report.alerts[0]?.severity).toBe('major');
    expect(report.alerts[0]?.direction).toBe('up');
  });

  it('computes a non-negative PSI for identical samples', () => {
    const sample = Array.from({ length: 50 }, (_, index) => index / 50);
    expect(populationStabilityIndex(sample, sample)).toBeGreaterThanOrEqual(0);
  });
});

describe('tree ensembles and contributions', () => {
  const tree: TreeEnsemble = {
    learningRate: 1,
    init: 0,
    features: ['x'],
    trees: [
      [
        { feature: 0, threshold: 0.5, left: 1, right: 2, value: 0 },
        { feature: -1, threshold: 0, left: -1, right: -1, value: 1 },
        { feature: -1, threshold: 0, left: -1, right: -1, value: -1 },
      ],
    ],
  };

  it('walks a flat tree without recursion', () => {
    expect(scoreTreeEnsemble({ x: 0 }, tree)).toBeCloseTo(1 / (1 + Math.exp(-1)), 6);
    expect(scoreTreeEnsemble({ x: 1 }, tree)).toBeCloseTo(1 / (1 + Math.exp(1)), 6);
  });

  it('scores a stacked linear plus tree model', () => {
    const model: ModelArtifact = {
      version: 'stack-test',
      featureSpecVersion: '1.3.0',
      kind: 'stack',
      intercept: -1,
      weights: { x: 2 },
      trees: tree,
      stack: { intercept: 0, linearWeight: 0.5, treeWeight: 0.5 },
      calibration: { kind: 'identity' },
    };
    const value = scoreModel({ x: 0 }, model);
    expect(value).toBeGreaterThan(0);
    expect(value).toBeLessThan(1);
  });

  it('returns centred, sorted feature contributions', () => {
    const model: ModelArtifact = {
      version: 'contrib-test',
      featureSpecVersion: '1.3.0',
      intercept: 0,
      weights: { a: 2, b: -1 },
      calibration: { kind: 'identity' },
      featureStats: {
        a: { mean: 1, scale: 1 },
        b: { mean: 0.5, scale: 1 },
      },
    };
    const contributions = featureContributions({ a: 3, b: 0.5 }, model);
    expect(contributions[0]).toMatchObject({ feature: 'a', contribution: 4, direction: 'risk' });
    expect(contributions[1]).toMatchObject({ feature: 'b', contribution: 0, direction: 'risk' });
  });
});
