import { readFileSync } from 'node:fs';

const ts = JSON.parse(readFileSync(new URL('./corpus-ts.json', import.meta.url)));
const py = JSON.parse(readFileSync(new URL('./corpus-py.json', import.meta.url)));

const aggregated = new Map();
let casesWithDiff = 0;
let largeScoreDiffs = 0;
for (let index = 0; index < Math.min(ts.length, py.length); index += 1) {
  const scoreDelta = Math.abs((ts[index].score ?? 0) - (py[index].score ?? 0));
  if (scoreDelta > 0.05) {
    largeScoreDiffs += 1;
    console.log(
      `score diff ${ts[index].name.padEnd(24)} ts=${ts[index].score.toFixed(4)} py=${py[index].score.toFixed(4)} attack=${py[index].name}`,
    );
  }
  const keys = new Set([...Object.keys(ts[index].features), ...Object.keys(py[index].features)]);
  let caseDiffs = 0;
  for (const key of keys) {
    const tv = ts[index].features[key];
    const pv = py[index].features[key];
    if (typeof tv !== 'number' || typeof pv !== 'number') continue;
    const delta = Math.abs(tv - pv);
    if (delta <= 1e-6) continue;
    caseDiffs += 1;
    const entry = aggregated.get(key) ?? { count: 0, maxDelta: 0, examples: [] };
    entry.count += 1;
    entry.maxDelta = Math.max(entry.maxDelta, delta);
    if (entry.examples.length < 2) entry.examples.push({ ts: tv, py: pv });
    aggregated.set(key, entry);
  }
  if (caseDiffs > 0) casesWithDiff += 1;
}

const rows = [...aggregated.entries()].sort((a, b) => b[1].maxDelta - a[1].maxDelta);
console.log(`cases: ${ts.length}, cases with feature diff: ${casesWithDiff}`);
console.log(`cases with score delta > 0.05: ${largeScoreDiffs}`);
console.log('(feature diffs are informational; score parity is the release gate)');
for (const [key, entry] of rows.slice(0, 30)) {
  console.log(
    `${key.padEnd(36)} cases=${String(entry.count).padStart(3)} maxDelta=${entry.maxDelta.toFixed(4)} examples=${JSON.stringify(entry.examples)}`,
  );
}
process.exitCode = largeScoreDiffs > 0 ? 1 : 0;
