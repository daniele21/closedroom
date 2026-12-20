import assert from 'node:assert/strict';
import { createSilenceAdvisory } from './src/hooks/silenceAdvisory.ts';

const mic = createSilenceAdvisory();
const system = createSilenceAdvisory();
for (let ms = 0; ms <= 130000; ms += 500) {
  assert.equal(mic.observe(-120, ms), ms === 120000);
  assert.equal(system.observe(ms === 60000 ? 0 : -120, ms), false);
}
assert.equal(system.observe(-120, 300000), false);
mic.reset();
for (let ms = 0; ms <= 120000; ms += 1000) {
  assert.equal(mic.observe(-110, ms), ms === 120000);
}
