/** Deterministic cache contract. No native hardware or real meeting data needed. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { dirname, join } from 'node:path';

const requireFrontend = createRequire(new URL('../../frontend/package.json', import.meta.url));
const ts = requireFrontend('typescript');
const source = readFileSync(new URL('../../frontend/src/api/queryCache.ts', import.meta.url), 'utf8');
const packageFile = requireFrontend.resolve('@tanstack/query-core/package.json');
const coreExports = JSON.parse(readFileSync(packageFile, 'utf8')).exports['.'].import.default;
const coreURL = pathToFileURL(join(dirname(packageFile), coreExports)).href;
const { outputText } = ts.transpileModule(source.replace('@tanstack/query-core', coreURL), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const cacheModule = 'data:text/javascript;base64,' + Buffer.from(outputText).toString('base64');
const { WorkspaceQueryCache, estimateQueryBytes, workspaceCache } = await import(cacheModule);

const pause = () => Promise.resolve();
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
};

{
  let now = 100;
  const cache = new WorkspaceQueryCache({ now: () => now, maxBytes: 120, maxEntries: 3, maxEntryBytes: 60 });
  let calls = 0;
  const loader = async () => ({ n: ++calls });
  const retained = await cache.read('first', loader, { size: 40, staleTime: 50, ttl: 100 });
  assert.equal(await cache.read('first', loader, { size: 40, staleTime: 50 }), retained);
  assert.equal(calls, 1);
  now = 151;
  assert.equal(cache.peek('first'), retained);
  assert.equal(cache.isFresh('first', 50), false);
  assert.deepEqual(await cache.read('first', loader, { size: 40, ttl: 100, staleTime: 50 }), { n: 2 });
  now = 252;
  assert.equal(cache.peek('first'), undefined);
  await cache.read('expired-before-mount', loader, { size: 40, ttl: 1 });
  now += 10;
  const unpinExpired = cache.subscribe('expired-before-mount', () => {});
  assert.equal(cache.peek('expired-before-mount'), undefined, 'mount must not revive expired data');
  unpinExpired();

  const events = [];
  const unsubscribe = cache.subscribe('pinned', event => events.push(event));
  await cache.read('pinned', loader, { size: 40, ttl: 1 });
  now += 10;
  await cache.read('old', loader, { size: 40 });
  await cache.read('new', loader, { size: 40 });
  cache.peek('old'); // access at same clock tick must still move it to MRU
  await cache.read('incoming', loader, { size: 40 });
  assert.ok(cache.peek('pinned'), 'active subscriber pins its value');
  assert.ok(cache.peek('old'));
  assert.equal(cache.peek('new'), undefined, 'least recently used entry evicted');
  const bytes = cache.stats().bytes;
  assert.deepEqual(await cache.read('oversize', async () => ({ big: true }), { size: 900 }), { big: true });
  assert.equal(cache.peek('oversize'), undefined);
  assert.equal(cache.stats().bytes, bytes, 'oversize bypass must not evict useful entries');
  cache.invalidate('pinned', { drop: true });
  assert.equal(cache.peek('pinned'), undefined);
  assert.deepEqual(events, ['updated', 'invalidated']);
  cache.clear();
  assert.equal(cache.stats().bytes, 0);
  assert.equal(events.at(-1), 'removed');
  unsubscribe();
  console.log('PASS freshness, independent expiry, weighted LRU, active pin, oversized bypass and invalidation events');
}

{
  const cache = new WorkspaceQueryCache();
  let calls = 0, underlying;
  const transport = deferred();
  const loader = signal => { calls++; underlying = signal; return transport.promise; };
  const cancel = new AbortController();
  const one = cache.read('shared', loader, { signal: cancel.signal });
  const two = cache.read('shared', loader);
  assert.equal(calls, 1);
  cancel.abort();
  await assert.rejects(one, { name: 'AbortError' });
  assert.equal(underlying.aborted, false, 'another consumer is still waiting');
  transport.resolve({ shared: 1 });
  assert.deepEqual(await two, { shared: 1 });

  const previous = deferred();
  const old = cache.read('change', () => previous.promise);
  cache.invalidate('change', { drop: true });
  const current = await cache.read('change', async () => ({ revision: 2 }));
  previous.resolve({ revision: 1 }); // simulate transport ignoring cancellation
  await assert.rejects(old, { name: 'AbortError' });
  assert.deepEqual(cache.peek('change'), current);
  const freshRead = cache.read('change', async () => ({ revision: 3 }));
  cache.invalidate('change', { drop: true });
  await assert.rejects(freshRead, { name: 'AbortError' });
  const unsubscribe = cache.subscribe('notification', event => {
    if (event === 'updated') cache.clear();
  });
  await assert.rejects(cache.read('notification', async () => 'obsolete'), { name: 'AbortError' });
  assert.equal(cache.peek('notification'), undefined, 'clearing during notification prevents stale delivery');
  unsubscribe();

  const cancelling = new AbortController();
  let signal;
  const pending = cache.read('cancel-all', s => {
    signal = s;
    return new Promise((_, reject) => s.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))));
  }, { signal: cancelling.signal });
  cancelling.abort();
  await assert.rejects(pending, { name: 'AbortError' });
  assert.ok(signal.aborted);
  assert.equal(cache.stats().inFlight, 0);
  cache.clear();
  console.log('PASS request deduplication, per-consumer abort and late stale result rejection');
}

{
  const cache = new WorkspaceQueryCache({ maxBytes: 160, maxEntryBytes: 100, maxEntries: 4 });
  const transport = deferred();
  let calls = 0, speculativeSignal;
  const speculative = cache.prefetch('hover', signal => {
    calls++; speculativeSignal = signal;
    return transport.promise;
  }, { size: 40 });
  assert.equal(await cache.prefetch('second', async () => { calls++; return 2; }), undefined);
  assert.equal(calls, 1);
  const visible = cache.read('hover', async () => { throw Error('duplicate'); }, { size: 40 });
  cache.setPrefetchBlocked(true);
  assert.equal(await speculative, undefined);
  assert.equal(speculativeSignal.aborted, false, 'visible consumer survived prefetch cancellation');
  assert.equal(await cache.prefetch('blocked', async () => { calls++; return 'never'; }), undefined);
  transport.resolve({ loaded: true });
  assert.deepEqual(await visible, { loaded: true });
  assert.equal(calls, 1);
  cache.setPrefetchBlocked(false);
  assert.deepEqual(await cache.prefetch('resumed', async () => ({ loaded: true })), { loaded: true });
  cache.clear();
  console.log('PASS one speculative request, workload block/cancel, visible request priority and resume');
}

{
  const cache = new WorkspaceQueryCache({ maxBytes: 1024, maxEntryBytes: 512, maxEntries: 8 });
  for (let i = 0; i < 100; i++) {
    await cache.read('project:' + i, async () => ({ id: i, text: 'a'.repeat(150) }), { size: 200 });
    assert.ok(cache.stats().bytes <= 1024);
    assert.ok(cache.stats().entries <= 5);
  }
  assert.equal(cache.stats().entries, 5);
  assert.equal(cache.stats().bytes, 1000);
  assert.equal(cache.stats().evictions, 95);
  assert.equal(cache.peek('project:0'), undefined);
  assert.ok(cache.peek('project:99'));
  assert.equal(estimateQueryBytes(new Blob(['binary']), 100), Infinity);
  assert.ok(estimateQueryBytes({ text: 'a'.repeat(1000) }, 100) > 100);
  await cache.read('invalid-size', async () => 'ok', { size: () => { throw new Error('test'); } });
  assert.equal(cache.peek('invalid-size'), undefined);
  const slow = deferred();
  const request = cache.read('session', () => slow.promise);
  cache.clear();
  slow.resolve('previous session');
  await assert.rejects(request, { name: 'AbortError' });
  await pause();
  assert.equal(cache.stats().bytes, 0);
  console.log('PASS 100 navigation memory plateau, binary exclusion and cleared session isolation');
}


// Integration with durable domain mutations and ASR job milestones.
{
  const invalidationSource = readFileSync(new URL('../../frontend/src/api/workspaceInvalidation.ts', import.meta.url), 'utf8');
  const compiled = ts.transpileModule(invalidationSource.replace("'./queryCache'", JSON.stringify(cacheModule)), {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const { onWorkspaceMutation, observeWorkspaceJobs, observeWorkspaceJob, resetWorkspaceScope } =
    await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));
  for (const key of ['meeting:a', 'meeting:ab', 'transcript:t', 'projects:summary', 'project:overview:One', 'meetings:summary:50']) {
    await workspaceCache.read(key, async () => ({ key }));
  }
  for (const key of ['turns:t:r1:page:0', 'turns:t:r1:search:term', 'turns:other:r1:page:0']) {
    await workspaceCache.read(key, async () => ({ key }));
  }
  onWorkspaceMutation('/v1/transcriptions/t/turns/search', 'POST');
  assert.equal(workspaceCache.isFresh('turns:t:r1:page:0'), true);
  onWorkspaceMutation('/v1/transcriptions/t/speaker-review', 'POST');
  assert.equal(workspaceCache.isFresh('turns:t:r1:page:0'), false);
  assert.equal(workspaceCache.isFresh('turns:t:r1:search:term'), false);
  assert.equal(workspaceCache.isFresh('turns:other:r1:page:0'), true);
  await workspaceCache.read('meeting:a', async () => ({ key: 'meeting:a' }));
  await workspaceCache.read('meeting:ab', async () => ({ key: 'meeting:ab' }));
  onWorkspaceMutation('/v1/recordings/a/chunks', 'POST');
  assert.equal(workspaceCache.isFresh('meeting:a'), true);
  onWorkspaceMutation('/v1/recordings/a', 'PATCH');
  assert.equal(workspaceCache.isFresh('meeting:a'), false);
  assert.equal(workspaceCache.isFresh('meeting:ab'), true);
  assert.equal(workspaceCache.isFresh('project:overview:One'), false);
  await workspaceCache.read('projects:summary', async () => ({ items: [] }));
  observeWorkspaceJobs([{ id: 'old', status: 'completed', type: 'transcription', recording_id: 'a' }]);
  assert.equal(workspaceCache.isFresh('projects:summary'), true);
  const job = { id: 'current', status: 'running', type: 'transcription', recording_id: 'a' };
  observeWorkspaceJob(job);
  assert.equal(workspaceCache.isFresh('projects:summary'), true);
  observeWorkspaceJob({ ...job, status: 'completed' });
  assert.equal(workspaceCache.isFresh('projects:summary'), false);
  await workspaceCache.read('projects:summary', async () => ({ items: [] }));
  observeWorkspaceJob({ ...job, status: 'completed' });
  assert.equal(workspaceCache.isFresh('projects:summary'), true);
  onWorkspaceMutation('/v1/meetings/a', 'DELETE');
  assert.equal(workspaceCache.peek('meeting:a'), undefined);
  assert.equal(workspaceCache.peek('transcript:t'), undefined);
  assert.equal(workspaceCache.peek('projects:summary'), undefined);
  resetWorkspaceScope();
  assert.equal(workspaceCache.stats().entries, 0);
  console.log('PASS mutation and progress milestone invalidation; exact recording identity, deletion and scope reset');
}
