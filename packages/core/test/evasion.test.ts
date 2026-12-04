import { describe, expect, it } from 'vitest';
import type { CanonicalReview } from '../src';
import { analyzeReview, normalizeReview } from '../src';

const baseReview: CanonicalReview = {
  id: 'evasion-1',
  itemId: 'item-1',
  reviewerId: 'reviewer-1',
  rating: 5,
  text: 'A normal review.',
  submittedAt: '2026-10-24T11:55:00Z',
};

describe('evasion analysis', () => {
  it('detects zero-width characters used to break up words', () => {
    const normalized = normalizeReview({
      ...baseReview,
      text: 'Best\u200b product\u200b ever made',
    });
    expect(normalized.stats.zeroWidthRemoved).toBe(2);
    expect(normalized.stats.evasionScore).toBeGreaterThanOrEqual(0.35);
  });

  it('detects leetspeak substitutions', () => {
    const normalized = normalizeReview({
      ...baseReview,
      text: 'Th1s pr0duct is aw3s0me and works gr8',
    });
    expect(normalized.stats.leetTokens).toBeGreaterThanOrEqual(2);
    expect(normalized.stats.evasionScore).toBeGreaterThanOrEqual(0.4);
  });

  it('detects letter spacing and punctuation noise', () => {
    const spaced = normalizeReview({ ...baseReview, text: 'g r e a t product' });
    expect(spaced.stats.spacedLetterRuns).toBe(1);
    const noisy = normalizeReview({ ...baseReview, text: 'Amazing!!!! Buy it now!!!!' });
    expect(noisy.stats.repeatedPunctuationRuns).toBeGreaterThanOrEqual(2);
  });

  it('does not flag ordinary numbers or normal prose', () => {
    const normalized = normalizeReview({
      ...baseReview,
      text: 'I bought the mp3 player and a 12mm drill bit; the battery lasted 4 hours.',
    });
    expect(normalized.stats.leetTokens).toBe(0);
    expect(normalized.stats.spacedLetterRuns).toBe(0);
    expect(normalized.stats.evasionScore).toBeLessThan(0.2);
  });

  it('emits a reason code for deliberate obfuscation', () => {
    const result = analyzeReview(
      {
        ...baseReview,
        text: 'Th1s pr0duct 1s perf3ctly gr8 and w0rks b3autifully',
      },
      {
        reviewer: {
          id: 'reviewer-1',
          accountCreatedAt: '2026-10-20T00:00:00Z',
          totalReviews: 3,
          reviewsLast24h: 3,
          recentIntervalsSeconds: [40, 55, 62, 44, 51],
        },
      },
      { now: '2026-10-24T12:00:00Z' },
    );
    expect(result.signals.some((signal) => signal.code === 'TEXT_EVASION_ATTEMPT')).toBe(true);
  });
});
