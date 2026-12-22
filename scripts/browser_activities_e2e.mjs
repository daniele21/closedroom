#!/usr/bin/env node
// Deterministic UI evidence. This does not prove native audio, TCC or MLX/Metal.
import { fixtureLocaleSource } from './ux_flows/browser_locale.mjs';
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
const root = process.cwd();
const evidence = path.resolve(process.env.CLOSEDROOM_ACTIVITIES_EVIDENCE || 'dist/evidence/browser-activities');
const chrome = process.env.CHROME_BINARY || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const port = async () => { const s = net.createServer(); await new Promise((r) => s.listen(0, '127.0.0.1', r)); const p = s.address().port; await new Promise((r) => s.close(r)); return p; };
const [backendPort, vitePort, debugPort] = await Promise.all([port(), port(), port()]);
const fixture = (id, status, type = 'transcription') => ({ id, status, type, scope_type: 'recording', scope_id: id, source_label: `Synthetic ${id}`, current_step: status, progress: 50, created_at: 1791970000, updated_at: 1791970000 });
let jobs = [fixture('first', 'transcribing_mic'), fixture('second', 'queued')];
let offline = false;
let captureBlocked = false;
let cancelCount = 0;
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const json = (value, code = 200) => { res.writeHead(code, { 'content-type': 'application/json' }); res.end(JSON.stringify(value)); };
  if (url.pathname === '/health') return json({ ok: true, default_model: 'synthetic', status: 'idle' });
  if (url.pathname === '/v1/audio/transcriptions' && req.method === 'POST') {
    // Exercise the upload NDJSON consumer with real incremental delivery.
    req.resume();
    const detail = { schema_version: 1, kind: 'asr_track_progress', track_id: 'file', track_label: 'sample.wav', track_index: 1, track_count: 1, audio_duration_seconds: 10, elapsed_seconds: 3, attempt: 1, eta_seconds: null };
    res.writeHead(200, { 'content-type': 'application/x-ndjson' });
    const send = (phase, processed, percent) => res.write(JSON.stringify({
      type: 'progress', step: 'transcribing',
      progress_detail: { ...detail, phase, processed_audio_seconds: processed, track_percent: percent },
    }) + '\n');
    send('detecting_speech', 0, 0);
    const timer = setTimeout(() => {
      send('transcribing', 4, 40);
      res.write(JSON.stringify({ type: 'progress', step: 'transcribing', message: '[00:00.000 --> 00:01.000] Synthetic preview' }) + '\n');
    }, 750);
    const finish = setTimeout(() => {
      send('finalizing_track', 10, 0);
      res.end(JSON.stringify({ type: 'completed', data: { text: 'Synthetic imported transcript', segments: [], language: 'en', stats: {} } }) + '\n');
    }, 4500);
    res.on('close', () => { clearTimeout(timer); clearTimeout(finish); });
    return;
  }
  if (url.pathname === '/v1/activities') return offline ? json({ detail: 'offline' }, 503) : json({ items: jobs, capture_blocked: captureBlocked, active_count: jobs.some((j) => j.status === 'transcribing_mic') ? 1 : 0, queue_depth: jobs.filter((j) => j.status === 'queued').length });
  if (url.pathname === '/v1/analysis-runs/doc-run') return json({
    id: 'doc-run', scope_type: 'inline_text', status: 'completed', result_markdown: 'Standalone result evidence',
  });
  if (url.pathname === '/v1/meetings/first') return json({
    id: 'first', recording: { id: 'first', title: 'Synthetic Meeting progress', project_name: 'E2E', status: 'recorded', mime_type: 'audio/wav', audio_file: 'synthetic.wav', bytes_written: 100, created_at: '2026-10-14T10:00:00Z', stopped_at: '2026-10-14T10:05:00Z', duration_seconds: 300 },
    transcription: null, analysis_runs: [], latest_analysis: {}, jobs, status: 'recorded', project_name: 'E2E', created_at: '2026-10-14T10:00:00Z', updated_at: '2026-10-14T10:05:00Z',
  });
  if (/^\/v1\/jobs\/[^/]+\/events$/.test(url.pathname)) {
    const id = url.pathname.split('/')[3];
    res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
    let sequence = 0;
    const send = () => { const item = jobs.find((j) => j.id === id); if (item) res.write(`data: ${JSON.stringify({ ...item, sequence: ++sequence })}\n\n`); };
    send();
    const interval = setInterval(send, 150);
    req.on('close', () => clearInterval(interval));
    return;
  }
  if (/^\/v1\/jobs\/[^/]+$/.test(url.pathname)) return json(jobs.find((j) => j.id === url.pathname.split('/')[3]) || {});
  if (url.pathname.includes('/screenshots') || url.pathname.includes('/notes')) return json({ items: [] });
  if (url.pathname.endsWith('/cancel')) { cancelCount++; jobs = jobs.map((j) => url.pathname.includes(j.id) ? { ...j, status: 'cancelled', current_step: 'cancelled' } : j); return json({}); }
  if (url.pathname === '/v1/session') return json({ ok: true });
  if (['/v1/projects', '/v1/project-summaries', '/v1/meetings', '/v1/meeting-summaries'].includes(url.pathname)) return json({ items: [] });
  if (url.pathname.startsWith('/brand/')) { res.writeHead(404); return res.end(); }
  return json({});
});
if (process.argv.includes('--fixture-only')) {
  const { serveFixture } = await import('./ux_flows/fixture.mjs');
  await serveFixture(server, backendPort);
}

await new Promise((r) => server.listen(backendPort, '127.0.0.1', r));
await fs.mkdir(evidence, { recursive: true });
const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'closedroom-activities-'));
const children = [];
let socket;
let timer;
let busyCapture = false;
let frame = 0;
const checkpoints = [];
let failed;
try {
  const vite = spawn('pnpm', ['exec', 'vite', '--host', '127.0.0.1', '--port', `${vitePort}`, '--strictPort'], { cwd: path.join(root, 'frontend'), env: { ...process.env, BACKEND_PORT: `${backendPort}` }, stdio: 'ignore' });
  children.push(vite);
  const browser = spawn(chrome, ['--headless=new', '--no-first-run', '--no-default-browser-check', `--remote-debugging-port=${debugPort}`, `--user-data-dir=${profile}`, 'about:blank'], { stdio: 'ignore' });
  children.push(browser);
  const ready = async (url) => { for (let i = 0; i < 100; i++) { try { const r = await fetch(url); if (r.ok) return r; } catch {} await sleep(100); } throw new Error(`Not ready: ${url}`); };
  await ready(`http://127.0.0.1:${vitePort}`);
  const targets = await (await ready(`http://127.0.0.1:${debugPort}/json/list`)).json();
  socket = new WebSocket(targets.find((t) => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((r, reject) => { socket.addEventListener('open', r, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  let sequence = 0;
  const pending = new Map();
  socket.addEventListener('message', ({ data }) => { const msg = JSON.parse(data); if (msg.id && pending.has(msg.id)) { const { resolve, reject, timeout } = pending.get(msg.id); clearTimeout(timeout); pending.delete(msg.id); msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result); } });
  const call = (method, params = {}) => new Promise((resolve, reject) => { const id = ++sequence; const timeout = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout ${method}`)); }, 10000); pending.set(id, { resolve, reject, timeout }); socket.send(JSON.stringify({ id, method, params })); });
  const evaluate = async (expression) => { const value = await call('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (value.exceptionDetails) throw new Error(JSON.stringify(value.exceptionDetails)); return value.result.value; };
  const assert = async (expression, label) => { for (let i = 0; i < 80; i++) { if (await evaluate(expression)) return; await sleep(100); } throw new Error(label); };
  const screenshot = async (filename) => { const shot = await call('Page.captureScreenshot', { format: 'png' }); await fs.writeFile(path.join(evidence, filename), Buffer.from(shot.data, 'base64')); };
  const checkpoint = async (name) => { await screenshot(`${name}.png`); checkpoints.push(name); };
  const refresh = () => assert(`(() => {
    const button = document.querySelector('[data-activities-page] header button');
    if (!button || button.disabled) return false;
    button.click(); return true;
  })()`, 'Refresh controls ready');
  await call('Page.enable');
  const fixtureLanguage = process.env.CLOSEDROOM_E2E_LANG || 'en';
  await call('Page.addScriptToEvaluateOnNewDocument', {
    source: fixtureLocaleSource(fixtureLanguage),
  });
  await call('Emulation.setDeviceMetricsOverride', { width: 1200, height: 900, deviceScaleFactor: 1, mobile: false });
  await call('Page.navigate', { url: `http://127.0.0.1:${vitePort}/#activities` });
  await assert(`!!document.querySelector('[data-activities-page]') && document.querySelectorAll('[data-activity-id]').length === 2`, 'active legacy ASR plus queued job visible');
  await fs.mkdir(path.join(evidence, 'frames'), { recursive: true });
  timer = setInterval(async () => { if (busyCapture) return; busyCapture = true; try { await screenshot(`frames/frame-${String(frame++).padStart(4, '0')}.png`); } catch (error) { failed ||= String(error); } finally { busyCapture = false; } }, 250);
  await assert(`document.querySelector('[data-activity-id="first"] [role="progressbar"]').getAttribute('aria-valuenow') === null && !document.querySelector('[data-activity-id="second"] [role="progressbar"]')`, 'phase percentages never presented as measured');
  await checkpoint('01-running-and-queued');
  jobs[0].progress_detail = { kind: 'asr_track_progress', phase: 'transcribing', track_id: 'mic', track_label: 'Microphone', track_index: 1, track_count: 2, track_percent: 40, processed_audio_seconds: 120, audio_duration_seconds: 300, elapsed_seconds: 20, eta_seconds: 30 };
  await refresh();
  await assert(`document.querySelector('[data-activity-id="first"] [role="progressbar"]').getAttribute('aria-valuenow') === '40' && document.body.innerText.includes('2:00/5:00')`, 'measured audio progress displayed');
  await checkpoint('02-measured-progress');
  await evaluate(`location.hash = '#projects'`);
  await assert(`!document.querySelector('[data-activities-page]')`, 'navigation leaves activities');
  await evaluate(`location.hash = '#activities'`);
  await assert(`!!document.querySelector('[data-activity-id="first"]')`, 'jobs survive navigation');
  await call('Emulation.setDeviceMetricsOverride', { width: 680, height: 900, deviceScaleFactor: 1, mobile: false });
  await checkpoint('03-return-compact');
  captureBlocked = true;
  await refresh();
  await assert(`document.body.innerText.includes('recording to end') || document.body.innerText.includes('termini la registrazione')`, 'capture wait explained');
  await checkpoint('04-capture-wait');
  offline = true;
  await refresh();
  await assert(`!!document.querySelector('[data-activities-page] [role="alert"]') && !!document.querySelector('[data-activity-id="first"]')`, 'offline retains stale state');
  await checkpoint('05-offline');
  offline = false;
  captureBlocked = false;
  await refresh();
  await assert(`!document.querySelector('[data-activities-page] [role="alert"]')`, 'reconnect reconciles');
  await evaluate(`document.querySelector('[data-activity-id="second"] button.text-danger').click()`);
  await assert(`!document.querySelector('[data-activity-id="second"] [data-meeting-job-progress]')`, 'queued cancellation becomes terminal');
  if (cancelCount !== 1) throw new Error('cancel submitted more than once');
  jobs[0] = { ...jobs[0], status: 'completed', current_step: 'completed' };
  await refresh();
  await assert(`!document.querySelector('[data-activity-id="first"] [data-meeting-job-progress]')`, 'completed moves to history');
  await checkpoint('06-terminal-history');
  await evaluate(`document.querySelector('[data-activity-id="first"] button').click()`);
  await assert(`location.hash === '#meeting/first'`, 'open result navigates to source');
  await assert(`!!document.querySelector('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)')`, 'meeting return action');
  await evaluate(`document.querySelector('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)').click()`);
  await assert(`location.hash === '#activities' && !!document.querySelector('[data-activities-page]')`, 'back preserves activities origin');
  await assert(`document.activeElement?.closest('[data-activity-id]')?.dataset.activityId === 'first'`, 'focus restored to first');
  jobs = [
    { ...fixture('first', 'failed'), failure_code: 'ffmpeg_incompatible', error: 'Traceback: /private/PRIVATE_AUDIO.wav' },
    { ...fixture('audio', 'failed'), failure_code: 'audio_unreadable' },
    { ...fixture('legacy', 'failed'), failure_code: 'PRIVATE_NEW_CODE' },
  ];
  await refresh();
  await assert(`document.querySelector('[data-activity-id="first"] [data-activity-failure-code="ffmpeg_incompatible"]')?.innerText.includes('FFmpeg')
    && document.querySelector('[data-activity-id="audio"] [data-activity-failure-code="audio_unreadable"]')
    && document.querySelector('[data-activity-id="legacy"] [data-activity-failure-code="unknown"]')
    && !document.body.innerText.includes('PRIVATE_AUDIO') && !document.body.innerText.includes('PRIVATE_NEW_CODE')`, 'bounded failure cause, recovery and safe fallback');
  await assert(`!document.querySelector('[data-activity-id="first"] details')?.open`, 'diagnostic code collapsed by default');
  await evaluate(`document.querySelector('[data-activity-id="first"] summary').click()`);
  await assert(`document.querySelector('[data-activity-id="first"] details')?.open && document.querySelector('[data-activity-id="first"] details').innerText.includes('ffmpeg_incompatible')`, 'diagnostic code available without traceback');
  await checkpoint('06c-failure-recovery');
  await evaluate(`document.querySelector('[data-activity-id="first"] button').click()`);
  await assert(`location.hash === '#meeting/first' && !!document.querySelector('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)')`, 'failed activity opens its original source');
  await evaluate(`document.querySelector('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)').click()`);
  await assert(`location.hash === '#activities' && document.activeElement?.closest('[data-activity-id]')?.dataset.activityId === 'first'`, 'failed activity return restores origin and focus');
  jobs = [{ ...fixture('doc', 'completed'), scope_type: 'inline_text', scope_id: 'doc-run' }];
  await refresh();
  await assert(`!!document.querySelector('[data-activity-id="doc"] button')`, 'document activity available');
  await evaluate(`document.querySelector('[data-activity-id="doc"] button').click()`);
  await assert(`location.hash === '#analysis/run/doc-run' && document.body.innerText.includes('Standalone result evidence')`, 'open analysis by run id');
  await checkpoint('06a-document-result');
  await evaluate(`document.querySelector('[data-workspace-page="analysis"] section button').click()`);
  await assert(`!!document.querySelector('[data-activities-page]')`, 'document back opens activities');
  await assert(`document.activeElement?.closest('[data-activity-id]')?.dataset.activityId === 'doc'`, 'focus restored to doc');
  await evaluate(`document.querySelector('[data-tour="new-meeting-btn"]').click()`);
  await assert(`!!document.querySelector('[data-create="import-audio"]')`, 'audio import always available');
  await evaluate(`document.querySelector('[data-create="import-audio"]').click()`);
  await assert(`location.hash === '#transcription/import-audio' && !!document.querySelector('input[accept="audio/*"]')`, 'audio import starts with file');
  await checkpoint('06b-direct-audio-import');
  const detail = { kind: 'asr_track_progress', phase: 'transcribing', track_id: 'mic', track_label: 'Microphone', track_index: 1, track_count: 2, track_percent: 40, processed_audio_seconds: 120, audio_duration_seconds: 300, elapsed_seconds: 20, eta_seconds: 30 };
  jobs = [{ ...fixture('first', 'transcribing_mic'), progress_detail: detail }];
  await evaluate(`location.hash = '#projects'`);
  await assert(`!document.querySelector('[data-meeting-job-progress]')`, 'leave result');
  await evaluate(`location.hash = '#meeting/first'`);
  await assert(`document.querySelector('[data-meeting-job-progress] [role="progressbar"]')?.getAttribute('aria-valuenow') === '40'`, 'Meeting shows legacy active status with measured progress');
  // The actual job stream must carry phases, including explicit fallback.
  const meetingBar = `document.querySelector('[data-meeting-job-progress] [role="progressbar"]')`;
  for (const [phase, en, it] of [
    ['detecting_speech', 'Detecting speech', 'Rilevamento voce'],
    ['loading_model', 'Loading model', 'Caricamento modello'],
    ['retrying_full_track', 'Retrying full audio track', 'Nuova elaborazione della traccia completa'],
    ['remote_processing', 'Processing with configured provider', 'Elaborazione con il provider configurato'],
    ['finalizing_track', 'Finalizing audio track', 'Finalizzazione traccia audio'],
  ]) {
    const label = fixtureLanguage === 'it' ? it : en;
    jobs[0].progress_detail = { ...detail, phase, track_percent: 0, processed_audio_seconds: 0, eta_seconds: null };
    try {
      await assert(`${meetingBar}?.hasAttribute('aria-valuenow') === false && ${meetingBar}?.getAttribute('aria-label') === ${JSON.stringify(label)}`, `Indeterminate phase ${phase} (${fixtureLanguage})`);
    } catch (error) {
      const observed = await evaluate(`JSON.stringify({ label: ${meetingBar}?.getAttribute('aria-label'), percent: ${meetingBar}?.getAttribute('aria-valuenow'), language: localStorage.getItem('ui_lang') })`);
      throw new Error(`${error.message}; observed ${observed}`);
    }
    await checkpoint(`phase-${phase}`);
  }
  jobs[0].progress_detail = { ...detail, phase: 'transcribing', track_percent: 18, processed_audio_seconds: 54, attempt: 2, eta_seconds: null };
  await assert(`${meetingBar}?.getAttribute('aria-valuenow') === '18'`, 'Fallback attempt resumes measured progress');
  jobs[0] = { ...jobs[0], status: 'transcribing_system', current_step: 'transcribing_system', progress_detail: { ...detail, track_id: 'system', track_label: 'Computer', track_percent: 65, processed_audio_seconds: 195 } };
  await assert(`document.querySelector('[data-meeting-job-progress] [role="progressbar"]')?.getAttribute('aria-valuenow') === '65'`, 'Meeting follows phase transition via SSE');
  await checkpoint('07-meeting-measured-sse');
  jobs = [{ ...fixture('parent', 'running', 'meeting_preparation'), scope_id: 'first', current_step: 'preparing_transcript' }, { ...fixture('child', 'transcribing_mic'), scope_id: 'first', parent_job_id: 'parent', progress_detail: detail }];
  await evaluate(`location.hash = '#projects'`);
  await assert(`!document.querySelector('[data-meeting-job-progress]')`, 'leave standalone job');
  await evaluate(`location.hash = '#meeting/first'`);
  await assert(`document.querySelectorAll('[data-meeting-job-progress]').length === 1 && document.querySelector('[data-meeting-job-progress] [role="progressbar"]')?.getAttribute('aria-valuenow') === '40'`, 'Preparation presents measured child once');
  jobs[1].progress_detail = { ...detail, track_percent: 70, processed_audio_seconds: 210 };
  await assert(`document.querySelector('[data-meeting-job-progress] [role="progressbar"]')?.getAttribute('aria-valuenow') === '70'`, 'Preparation follows measured child SSE');
  await checkpoint('08-parent-child-progress');

} catch (error) { failed = String(error.stack || error); }
finally {
  clearInterval(timer);
  while (busyCapture) await sleep(50);
  socket?.close();
  for (const child of children.reverse()) { child.kill('SIGTERM'); await Promise.race([new Promise((r) => child.once('exit', r)), sleep(3000)]); if (child.exitCode === null) child.kill('SIGKILL'); }
  await new Promise((r) => server.close(r));
  // Chromium descendants can still flush their profile after the parent exits.
  // Retry the real teardown; never ignore residue or turn ENOTEMPTY into PASS.
  await fs.rm(profile, { recursive: true, force: true, maxRetries: 12, retryDelay: 250 });
}
if (frame > 0) {
  const ffmpeg = spawn('ffmpeg', ['-y', '-framerate', '4', '-i', path.join(evidence, 'frames/frame-%04d.png'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', path.join(evidence, 'activities.mp4')], { stdio: 'ignore' });
  const code = await new Promise((r) => ffmpeg.once('exit', r));
  if (code !== 0) failed ||= 'Media encoding failed';
}
await fs.writeFile(path.join(evidence, 'manifest.json'), JSON.stringify({ status: failed ? 'FAIL' : 'PASS', source_revision: process.env.E2E_SOURCE_REVISION || 'working-tree', fidelity: 'host_or_fake', evidence_mode: 'full_media', checkpoints, video: frame > 0 ? 'activities.mp4' : null, error: failed, known_gaps: ['WKWebView', 'physical audio/TCC', 'MLX/Metal'] }, null, 2));
if (failed) { console.error(failed); process.exitCode = 1; } else console.log(`PASS Activities UI; ${checkpoints.length} checkpoints: ${evidence}`);
