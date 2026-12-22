// Pure regression of the common fixture initialization, independent of host locale.
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { fixtureLocaleSource, pinWebDriverFixtureLocale } from './ux_flows/browser_locale.mjs';

for (const language of ['en', 'it']) {
  const writes = [];
  for (const hostname of ['127.0.0.1', '', 'example.invalid']) {
    vm.runInNewContext(fixtureLocaleSource(language), {
      location: { hostname },
      localStorage: { setItem: (...args) => writes.push(args) },
    });
  }
  assert.deepEqual(writes, [['ui_lang', language]]);
}
assert.throws(() => fixtureLocaleSource('fr'), /Unsupported fixture locale/);
const calls = [];
const driver = async (...args) => {
  calls.push(args);
  return { identifier: 'script-1' };
};
await pinWebDriverFixtureLocale(driver, 12345, 'test-session');
assert.deepEqual(calls, [[12345, 'POST', '/session/test-session/goog/cdp/execute', {
  cmd: 'Page.addScriptToEvaluateOnNewDocument',
  params: { source: fixtureLocaleSource('en') },
}]]);
await assert.rejects(() => pinWebDriverFixtureLocale(async () => ({}), 12345, 'test-session'), /not registered/);
console.log('PASS deterministic browser fixture locale and registration');
