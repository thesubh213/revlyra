import type { FeatureSet, FeatureStat, ModelArtifact } from '../types';

/**
 * Feature drift monitoring.
 *
 * A model trained on last quarter's traffic silently degrades when the input
 * distribution moves. We monitor each feature with the Population Stability
 * Index (PSI) against reference quantile bins stored in the model artifact,
 * plus an approximate Kolmogorov-Smirnov distance at those bin edges.
 *
 * PSI thresholds follow the standard industry convention:
 *   < 0.10 stable, 0.10-0.25 moderate, > 0.25 major.
 */

export interface DriftAlert {
  feature: string;
  psi: number;
  ks: number;
  severity: 'stable' | 'moderate' | 'major';
  direction: 'up' | 'down' | 'stable';
  referenceMean: number;
  currentMean: number;
}

export interface DriftReport {
  healthy: boolean;
  featuresMonitored: number;
  maxPsi: number;
  maxKs: number;
  alerts: DriftAlert[];
  generatedAt: string;
}

const DEFAULT_BINS = 10;

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function edgesFromQuantiles(quantiles: number[] | undefined, fallbackMean: number): number[] {
  if (quantiles && quantiles.length >= 2) {
    const edges = [...quantiles].sort((a, b) => a - b);
    // De-duplicate identical edges; a constant feature has no drift signal.
    return edges.filter((value, index) => index === 0 || value > edges[index - 1]!);
  }
  // Without quantiles, build a normal-ish grid around the reference mean.
  const edges: number[] = [];
  for (let index = 0; index <= DEFAULT_BINS; index += 1) {
    edges.push(fallbackMean + (index / DEFAULT_BINS - 0.5) * 2);
  }
  return edges;
}

function quantileEdgesFromSample(sample: number[], bins = DEFAULT_BINS): number[] {
  const sorted = [...sample].sort((a, b) => a - b);
  const edges: number[] = [];
  for (let index = 0; index <= bins; index += 1) {
    const position = (index / bins) * (sorted.length - 1);
    const lower = Math.floor(position);
    const upper = Math.ceil(position);
    const value =
      lower === upper
        ? sorted[lower]!
        : sorted[lower]! * (1 - (position - lower)) + sorted[upper]! * (position - lower);
    if (edges.length === 0 || value > edges[edges.length - 1]!) edges.push(value);
  }
  return edges;
}

function bucketOf(value: number, edges: number[]): number {
  let low = 0;
  let high = edges.length - 1;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (value < edges[mid]!) high = mid;
    else low = mid + 1;
  }
  // `low` is the first edge strictly greater than `value`; the containing
  // bucket is one below it, clamped into range.
  return Math.max(0, Math.min(edges.length - 2, low - 1));
}

export function populationStabilityIndex(reference: number[], current: number[]): number {
  if (reference.length === 0 || current.length === 0) return 0;
  const edges = quantileEdgesFromSample(reference);
  const buckets = Math.max(1, edges.length - 1);
  const refCounts = new Array<number>(buckets).fill(0);
  const curCounts = new Array<number>(buckets).fill(0);
  for (const value of reference) refCounts[Math.min(buckets - 1, bucketOf(value, edges))]! += 1;
  for (const value of current) curCounts[Math.min(buckets - 1, bucketOf(value, edges))]! += 1;

  let psi = 0;
  for (let index = 0; index < buckets; index += 1) {
    const expected = Math.max(1e-6, (refCounts[index] ?? 0) / reference.length);
    const actual = Math.max(1e-6, (curCounts[index] ?? 0) / current.length);
    psi += (actual - expected) * Math.log(actual / expected);
  }
  return Number(Math.max(0, psi).toFixed(4));
}

export function ksDistance(reference: number[], current: number[]): number {
  if (reference.length === 0 || current.length === 0) return 0;
  const edges = quantileEdgesFromSample(reference);
  let max = 0;
  for (const edge of edges) {
    const refCdf = reference.filter((value) => value <= edge).length / reference.length;
    const curCdf = current.filter((value) => value <= edge).length / current.length;
    max = Math.max(max, Math.abs(refCdf - curCdf));
  }
  return Number(clamp(max, 0, 1).toFixed(4));
}

function severityOf(psi: number): DriftAlert['severity'] {
  if (psi >= 0.25) return 'major';
  if (psi >= 0.1) return 'moderate';
  return 'stable';
}

/** PSI when the reference distribution is defined by equal-mass quantile bins. */
function psiAgainstQuantileEdges(edges: number[], current: number[]): number {
  const buckets = Math.max(1, edges.length - 1);
  const counts = new Array<number>(buckets).fill(0);
  for (const value of current) counts[Math.min(buckets - 1, bucketOf(value, edges))]! += 1;
  const expected = 1 / buckets;
  let psi = 0;
  for (const count of counts) {
    const actual = Math.max(1e-6, count / current.length);
    psi += (actual - expected) * Math.log(actual / expected);
  }
  return Number(Math.max(0, psi).toFixed(4));
}

function ksAgainstQuantileEdges(edges: number[], current: number[]): number {
  const buckets = Math.max(1, edges.length - 1);
  let max = 0;
  for (let index = 0; index <= buckets; index += 1) {
    const edge = edges[Math.min(index, edges.length - 1)]!;
    const refCdf = index / buckets;
    const curCdf = current.filter((value) => value <= edge).length / current.length;
    max = Math.max(max, Math.abs(refCdf - curCdf));
  }
  return Number(clamp(max, 0, 1).toFixed(4));
}

function mean(values: number[]): number {
  if (values.length === 0) return 0;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

/** Monitor a batch of extracted features against reference statistics. */
export function auditFeatureDrift(
  batch: FeatureSet[],
  reference: Record<string, FeatureStat> | undefined,
  options: { top?: number; minSamples?: number } = {},
): DriftReport {
  const top = options.top ?? 8;
  const minimum = options.minSamples ?? 30;
  const alerts: DriftAlert[] = [];
  if (!reference || batch.length < minimum) {
    return {
      healthy: true,
      featuresMonitored: 0,
      maxPsi: 0,
      maxKs: 0,
      alerts,
      generatedAt: new Date().toISOString(),
    };
  }

  for (const [feature, stat] of Object.entries(reference)) {
    const current = batch
      .map((row) => row[feature])
      .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
    if (current.length < minimum) continue;
    if (!stat.quantiles || stat.quantiles.length < 2) continue;
    const edges = edgesFromQuantiles(stat.quantiles, stat.mean ?? 0);
    if (edges.length < 2) continue;
    const psi = psiAgainstQuantileEdges(edges, current);
    const ks = ksAgainstQuantileEdges(edges, current);
    const currentMean = mean(current);
    const delta = currentMean - (stat.mean ?? 0);
    alerts.push({
      feature,
      psi,
      ks,
      severity: severityOf(psi),
      direction: Math.abs(delta) <= 1e-9 ? 'stable' : delta > 0 ? 'up' : 'down',
      referenceMean: Number((stat.mean ?? 0).toFixed(4)),
      currentMean: Number(currentMean.toFixed(4)),
    });
  }

  alerts.sort((a, b) => b.psi - a.psi || b.ks - a.ks);
  const topAlerts = alerts.slice(0, top);
  return {
    healthy: topAlerts.every((alert) => alert.severity !== 'major'),
    featuresMonitored: alerts.length,
    maxPsi: topAlerts[0]?.psi ?? 0,
    maxKs: Math.max(0, ...topAlerts.map((alert) => alert.ks)),
    alerts: topAlerts,
    generatedAt: new Date().toISOString(),
  };
}

/** Convenience: drift report for a model artifact and a feature batch. */
export function auditModelDrift(model: ModelArtifact, batch: FeatureSet[]): DriftReport {
  return auditFeatureDrift(batch, model.featureStats);
}
