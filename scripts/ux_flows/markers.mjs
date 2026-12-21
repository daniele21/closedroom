// Differential test against the previous exhaustive interval search.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { performance } from 'node:perf_hooks';

const requireFrontend = createRequire(new URL('../../frontend/package.json', import.meta.url));
const ts = requireFrontend('typescript');
const source = readFileSync(new URL('../../frontend/src/components/transcription/placeMarkers.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { orderedForMarkers, placeMarkers } = await import('data:text/javascript;base64,' + Buffer.from(outputText).toString('base64'));

function exhaustive(segments, markers) {
  const anchored = new Map();
  const standalone = [];
  const sorted = [...markers].sort((a, b) => a.timestamp - b.timestamp || a.sequence - b.sequence || a.id.localeCompare(b.id));
  for (const marker of sorted) {
    const [anchor] = segments.filter(s => s.start <= marker.timestamp && marker.timestamp <= s.end)
      .sort((a, b) => b.start - a.start || a.end - b.end || a.id - b.id);
    if (!anchor) standalone.push(marker);
    else {
      if (!anchored.has(anchor.id)) anchored.set(anchor.id, []);
      anchored.get(anchor.id).push(marker);
    }
  }
  return { anchored, standalone };
}

function sweep(segments, markers) {
  return placeMarkers(orderedForMarkers(segments), markers, m => m.id);
}

// A chronological ASR response should never be duplicated even with active markers.
const chronological = Object.freeze([{ id: 0, start: 0, end: 1 }, { id: 1, start: 1, end: 2 }]);
assert.equal(orderedForMarkers(chronological), chronological);
assert.deepEqual(orderedForMarkers(Object.freeze([...chronological].reverse())), chronological);

// Fixed seed, deliberately small coordinate range for ties, gaps and overlaps.
let seed = 127;
function sample(limit) {
  seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
  return Math.floor(seed * limit / 2 ** 32);
}
for (let i = 0; i < 1000; i++) {
  const segments = Array.from({ length: sample(40) }, (_, id) => {
    const start = sample(30);
    return Object.freeze({ id, start, end: start + sample(7) });
  });
  const markers = Array.from({ length: sample(30) }, (_, id) =>
    Object.freeze({ id: String(id), timestamp: sample(80) / 2, sequence: sample(3) }));
  assert.deepEqual(sweep(Object.freeze(segments), Object.freeze(markers)), exhaustive(segments, markers));
}
console.log('PASS 1,000 marker placement comparisons');

if (process.argv.includes('--benchmark')) {
  const segments = Array.from({ length: 6000 }, (_, id) => ({ id, start: id, end: id + 1 }));
  const markers = Array.from({ length: 200 }, (_, id) => ({ id: String(id), timestamp: id * 30 + 0.5, sequence: id }));
  const results = { exhaustive: [], sweep: [] };
  for (let i = 0; i < 60; i++) {
    for (const fn of i % 2 ? [exhaustive, sweep] : [sweep, exhaustive]) {
      const start = performance.now();
      const result = fn(segments, markers);
      const elapsed = performance.now() - start;
      assert.equal(result.anchored.size, 200);
      if (i >= 10) results[fn.name].push(elapsed);
    }
  }
  for (const [name, values] of Object.entries(results)) {
    values.sort((a, b) => a - b);
    console.log(name, 'median ms', (values[24] + values[25]) / 2);
  }
}
