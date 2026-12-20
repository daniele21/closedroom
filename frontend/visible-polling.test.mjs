import assert from 'node:assert/strict';
import { visiblePolling } from './src/hooks/visiblePolling.ts';

const timers = new Map();
let calls = 0;
let id = 0;
globalThis.document = { hidden: true };
globalThis.window = {
  setInterval(fn, ms) { assert.equal(ms, 5000); timers.set(++id, fn); return id; },
  clearInterval(key) { timers.delete(key); },
};
const poll = visiblePolling(() => calls++, 5000);
poll.update();
assert.equal(timers.size, 0);
document.hidden = false;
poll.update();
poll.update();
assert.equal(calls, 1);
assert.equal(timers.size, 1);
timers.get(id)();
assert.equal(calls, 2);
document.hidden = true;
poll.update();
assert.equal(timers.size, 0);
document.hidden = false;
poll.update();
assert.equal(calls, 3);
poll.stop();
assert.equal(timers.size, 0);
