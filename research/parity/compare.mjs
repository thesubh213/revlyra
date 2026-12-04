import { readFileSync } from 'node:fs';

const ts = JSON.parse(readFileSync(new URL('./ts.json', import.meta.url)));
const py = JSON.parse(readFileSync(new URL('./py.json', import.meta.url)));

let failures = 0;
for (let index = 0; index < Math.min(ts.length, py.length); index += 1) {
  const t = ts[index];
  const p = py[index];
  console.log(`\n${t.name}: score ts=${t.score.toFixed(4)} py=${p.score.toFixed(4)}`);
  const keys = new Set([...Object.keys(t.features), ...Object.keys(p.features)]);
  const diffs = [];
  for (const key of keys) {
    const tv = t.features[key];
    const pv = p.features[key];
    if (typeof tv !== 'number' || typeof pv !== 'number') {
      if (tv !== pv) diffs.push({ key, tv, pv });
      continue;
    }
    const delta = Math.abs(tv - pv);
    if (delta > 1e-6) diffs.push({ key, tv, pv, delta });
  }
  diffs.sort((a, b) => (b.delta ?? 0) - (a.delta ?? 0));
  console.log(`  feature diffs: ${diffs.length}`);
  for (const diff of diffs.slice(0, 12)) {
    console.log(
      `  ${diff.key.padEnd(34)} ts=${String(diff.tv).slice(0, 12).padEnd(12)} py=${String(diff.pv).slice(0, 12)} delta=${diff.delta?.toFixed(4) ?? 'type'}`,
    );
  }
  failures += diffs.filter((diff) => (diff.delta ?? 1) > 0.01).length;
}
console.log(`\nlarge feature diffs: ${failures}`);
process.exitCode = failures > 20 ? 1 : 0;
