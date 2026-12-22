// Check both dictionaries without including test helpers in application code.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const src = fileURLToPath(new URL('../../frontend/src/', import.meta.url));
const ts = createRequire(new URL('../../frontend/package.json', import.meta.url))('typescript');

async function load(lang) {
  const source = readFileSync(join(src, 'i18n/locales', lang + '.ts'), 'utf8');
  const js = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const { default: messages } = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));
  const keys = new Map();
  function visit(value, prefix = '') {
    if (typeof value === 'string') {
      keys.set(prefix, (value.match(/\{\w+\}/g) ?? []).sort());
      return;
    }
    assert.ok(value && typeof value === 'object' && !Array.isArray(value),
      'Invalid locale entry: ' + prefix);
    for (const [name, entry] of Object.entries(value)) {
      visit(entry, prefix ? prefix + '.' + name : name);
    }
  }
  visit(messages);
  return keys;
}

const en = await load('en');
const it = await load('it');
assert.deepEqual(en, it, 'Locale keys and substitutions must match');
const sections = new Set([...en.keys()].map(k => k.split('.')[0]));
const missing = new Set();
function check(key) {
  if (!en.has(key)) missing.add(key);
}
for (const path of readdirSync(src, { recursive: true })) {
  if (!/\.tsx?$/.test(path)) continue;
  const source = readFileSync(join(src, path), 'utf8');
  // Also catch keys passed through config objects and conditional expressions.
  for (const [, section, name] of source.matchAll(/['"`](\w+)\.([\w]+(?:\.[\w]+)*)['"`]/g)) {
    if (sections.has(section)) check(section + '.' + name);
  }
  for (const [, key] of source.matchAll(/(?:\b(?:t|translate)\(\s*|\b\w*Key:\s*)['"]([a-zA-Z]+(?:\.\w+)+)['"]/g)) check(key);
}
for (const id of ['visual_processing', 'audio_intelligence', 'saving']) {
  for (const suffix of ['Label', 'Desc']) check('transcription.finalization_' + id + suffix);
}
for (let step = 1; step <= 5; step++) {
  for (const suffix of ['', 'Objective']) check('workspace.loaderTranscriptionStep' + step + suffix);
}
assert.deepEqual([...missing], [], 'Missing translation');
console.log('PASS', en.size, 'paired translations');
