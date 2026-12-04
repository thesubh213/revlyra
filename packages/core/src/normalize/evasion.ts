/**
 * Evasion analysis for review text.
 *
 * Coordinated campaigns increasingly hide duplicate text behind zero-width
 * characters, homoglyphs, leetspeak, letter spacing and punctuation noise.
 * Unicode normalization already repairs some of it; this module measures the
 * *attempt* itself so a review can be flagged even when the cleaned text no
 * longer matches anything in the index.
 *
 * Deliberately conservative: ordinary enthusiasm ("soooo good") and normal
 * numeric detail ("12mm", "mp3") must not trigger the signal.
 */

const LEET_DIGITS: Record<string, string> = {
  '0': 'o',
  '3': 'e',
  '4': 'a',
  '5': 's',
  '7': 't',
  '8': 'b',
  '9': 'g',
  '@': 'a',
  $: 's',
};

const VOWELS = /[aeiouy]/;
const WORD_RE = /[\p{L}\p{N}@$]+/gu;
const ELONGATION_RE = /([a-z])\1{2,}/giu;
const SPACED_LETTERS_RE = /\b(?:[a-z]\s){4,}[a-z]\b/iu;
const REPEATED_PUNCT_RE = /([!?.,])\1{2,}/gu;
const BIDI_RE = /[\u202a-\u202e\u2066-\u2069]/gu;

export interface EvasionSignals {
  score: number;
  zeroWidth: number;
  homoglyphs: number;
  mixedScript: boolean;
  bidiControls: number;
  leetTokens: number;
  elongatedTokens: number;
  spacedLetterRuns: number;
  repeatedPunctuationRuns: number;
  rationale: string[];
}

export interface UnicodeEvasionStats {
  zeroWidthRemoved: number;
  homoglyphsMapped: number;
  mixedScriptTokens: number;
}

function looksLeet(token: string): boolean {
  if (token.length < 4) return false;
  if (!/\p{L}/u.test(token)) return false;
  let substitutions = 0;
  let mapped = '';
  let endsWithDigit = false;
  for (let index = 0; index < token.length; index += 1) {
    const char = token[index]!.toLowerCase();
    const replacement = LEET_DIGITS[char];
    if (replacement !== undefined) {
      substitutions += 1;
      mapped += replacement;
      endsWithDigit = index === token.length - 1;
    } else {
      mapped += char;
    }
  }
  if (substitutions === 0) return false;
  // "mp3" / "gr8" style model numbers carry a single trailing digit only.
  if (substitutions === 1 && endsWithDigit) return false;
  // A token that starts with digits is only convincing with heavy substitution
  // ("4m4z1ng"); otherwise it is a measurement like "12mm".
  if (/^\d/u.test(token) && substitutions < 3) return false;
  return VOWELS.test(mapped);
}

export function analyzeEvasion(rawText: string, unicode: UnicodeEvasionStats): EvasionSignals {
  const text = rawText.normalize('NFKC');
  const tokens = text.match(WORD_RE) ?? [];
  let leetTokens = 0;
  for (const token of tokens) {
    if (looksLeet(token)) leetTokens += 1;
  }

  const elongatedTokens = (text.match(ELONGATION_RE) ?? []).length;
  const spacedLetterRuns = (text.match(SPACED_LETTERS_RE) ?? []).length;
  const repeatedPunctuationRuns = (text.match(REPEATED_PUNCT_RE) ?? []).length;
  const bidiControls = (text.match(BIDI_RE) ?? []).length;

  const rationale: string[] = [];
  if (unicode.zeroWidthRemoved > 0) rationale.push('ZERO_WIDTH_CHARACTERS');
  if (unicode.homoglyphsMapped >= 2) rationale.push('HOMOGLYPHS');
  if (unicode.mixedScriptTokens > 0) rationale.push('MIXED_SCRIPT_TOKENS');
  if (bidiControls > 0) rationale.push('BIDI_CONTROLS');
  if (leetTokens > 0) rationale.push('LEETSPEAK');
  if (spacedLetterRuns > 0) rationale.push('SPACED_LETTERS');
  if (elongatedTokens > 2) rationale.push('ELONGATION');
  if (repeatedPunctuationRuns > 2) rationale.push('PUNCTUATION_NOISE');

  const score = Math.min(
    1,
    (unicode.zeroWidthRemoved > 0 ? 0.35 : 0) +
      Math.min(1, unicode.homoglyphsMapped / 2) * 0.3 +
      (unicode.mixedScriptTokens > 0 ? 0.2 : 0) +
      Math.min(1, bidiControls / 1) * 0.45 +
      Math.min(1, leetTokens / 2) * 0.4 +
      Math.min(1, spacedLetterRuns) * 0.45 +
      Math.min(1, elongatedTokens / 4) * 0.1 +
      Math.min(1, repeatedPunctuationRuns / 3) * 0.15,
  );

  return {
    score: Number(score.toFixed(4)),
    zeroWidth: unicode.zeroWidthRemoved,
    homoglyphs: unicode.homoglyphsMapped,
    mixedScript: unicode.mixedScriptTokens > 0,
    bidiControls,
    leetTokens,
    elongatedTokens,
    spacedLetterRuns,
    repeatedPunctuationRuns,
    rationale,
  };
}
