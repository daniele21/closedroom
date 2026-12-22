#!/usr/bin/env node
// Synthetic high-volume catalog shared by all compared frontend builds.
import http from 'node:http';
import { readFileSync, statSync } from 'node:fs';
import { resolve, sep, extname } from 'node:path';

// Audit-only optional loopback static hosting, to remove Playwright interception.
const staticRoot = process.env.UX_FIXTURE_STATIC_ROOT ? resolve(process.env.UX_FIXTURE_STATIC_ROOT) : null;
const mime = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2', '.ico': 'image/x-icon' };
function staticAsset(url, res) {
  if (!staticRoot) return false;
  const path = resolve(staticRoot, '.' + (url.pathname === '/' ? '/index.html' : url.pathname));
  if (!path.startsWith(staticRoot + sep)) return false;
  try {
    if (!statSync(path).isFile()) return false;
    const body = readFileSync(path);
    res.writeHead(200, { 'content-type': mime[extname(path)] || 'application/octet-stream',
      'content-security-policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self' data:; media-src 'self' blob:",
      'content-length': body.length });
    res.end(body);
    return true;
  } catch { return false; }
}

const PROJECTS = 10;
const MEETINGS_PER_PROJECT = 10;
const SEGMENTS = 1000;
const now = Date.now();
const projects = [];
const projectSummaries = [];
const overviews = new Map();
const meetings = [];
const meetingSummaries = [];
const encoded = (value) => Buffer.from(JSON.stringify(value));
const counts = {};
const delays = new Map();
const bytes = {};
for (let p = 0; p < PROJECTS; p++) {
  const name = `Project ${String(p).padStart(2, '0')}`;
  const items = [];
  const compact = [];
  for (let m = 0; m < MEETINGS_PER_PROJECT; m++) {
    const id = `${String(p).padStart(2, '0')}-${String(m).padStart(2, '0')}`;
    const created_at = new Date(now - (p * MEETINGS_PER_PROJECT + m) * 60000).toISOString();
    const recording = { id, title: `Meeting ${id}`, status: 'completed', mime_type: 'audio/wav',
      audio_file: 'synthetic.wav', bytes_written: 100000, duration_seconds: 3600,
      project_name: name, created_at, stopped_at: created_at };
    const segments = Array.from({length: SEGMENTS}, (_, i) => ({ id: i, start: i * 3, end: i * 3 + 3,
      text: `Meeting ${id} turn ${i}: We have confirmed the implementation and reviewed the follow-up work today.` }));
    const metadata = { id: `${id}-transcript`, recording_id: id, timestamp: created_at, model: 'synthetic',
      language: 'en', audio_filename: 'synthetic.wav', stats: { outcome_status: 'completed' } };
    const transcription = { ...metadata, segments, text: segments.map(s => s.text).join(' ') };
    const run = { id: `${id}-brief`, status: 'completed', analysis_type: 'meeting_brief',
      result_markdown: `Decision for ${id}: complete follow-up.`, created_at };
    const entry = { recording, transcription, analysis: run, analysis_runs: [run] };
    const small = { ...entry, transcription: { ...metadata, text: transcription.text.slice(0, 1000),
      text_preview: transcription.text.slice(0, 240), text_truncated: true,
      stats: { outcome_status: 'completed', segment_count: segments.length } } };
    const meeting = { id, jobs: [], latest_analysis: { meeting_brief: run }, project_name: name,
      status: 'ready', created_at, updated_at: created_at };
    items.push(entry);
    compact.push(small);
    // The legacy meeting-list endpoint already truncates transcripts. Its expensive
    // full payload is /v1/projects, not /v1/meetings. Preserve that distinction.
    const { analysis, ...summaryEntry } = small;
    const legacyEntry = { ...summaryEntry, recording: { ...recording, audio_tracks: [] },
      transcription: { ...small.transcription, stats: { outcome_status: 'completed', segment_count: segments.length } } };
    meetings.push({ ...meeting, ...legacyEntry });
    meetingSummaries.push({ ...meeting, ...summaryEntry });
  }
  projects.push({ name, items, is_unassigned: false });
  overviews.set(name, encoded({ project: { name, items: compact, is_unassigned: false } }));
  projectSummaries.push({ name, is_unassigned: false, meeting_count: items.length,
    latest_meeting_at: items[0].recording.created_at });
}
const legacyCatalog = encoded({ items: projects });
const compactCatalog = encoded({ items: projectSummaries });
if (meetings.length !== PROJECTS * MEETINGS_PER_PROJECT || new Set(meetings.map(m => m.id)).size !== meetings.length
  || legacyCatalog.length < 100 * compactCatalog.length) throw Error('Invalid large catalog fixture');

function send(res, payload, name, status = 200) {
  const body = Buffer.isBuffer(payload) ? payload : encoded(payload);
  if (name) {
    counts[name] = (counts[name] || 0) + 1;
    bytes[name] = (bytes[name] || 0) + body.length;
  }
  res.writeHead(status, {'content-type': 'application/json; charset=utf-8', 'content-length': body.length,
    'cache-control': 'no-store'});
  res.end(body);
}

const paginated = new Map();
function meetingsResponse(url, source) {
  const key = url.pathname + url.search;
  if (paginated.has(key)) return paginated.get(key);
  const query = (url.searchParams.get('q') || '').toLowerCase();
  let items = source.filter(i => i.recording.title.toLowerCase().includes(query));
  if (url.pathname === '/v1/meeting-summaries' && url.searchParams.has('q')) {
    items = items.map(({id, recording, project_name, created_at}) => ({ id,
      recording: {title: recording.title, archived_at: recording.archived_at}, project_name, created_at }));
  }
  const limit = Number(url.searchParams.get('limit') || items.length);
  const page = Number(url.searchParams.get('page') || 1);
  const body = encoded({items: items.slice((page - 1) * limit, page * limit), total: items.length,
    limit, page, has_more: page * limit < items.length});
  paginated.set(key, body);
  return body;
}
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  const name = url.pathname.split('/').pop();
  switch (url.pathname) {
    case '/v1/session': return send(res, {ok: true});
    case '/health': return send(res, {ok: true, server: 'browser-fixture', backend: 'synthetic',
      default_model: 'synthetic/model', status: 'idle', endpoints: [], recordings: true});
    case '/v1/activities': return send(res, {items: [], active_count: 0, queue_depth: 0, capture_blocked: false});
    case '/v1/projects': return send(res, legacyCatalog, name);
    case '/v1/project-summaries': return send(res, compactCatalog, name);
    case '/v1/project-overview': {
      const project = url.searchParams.get('name');
      const body = overviews.get(project);
      if (!body) return send(res, {detail: 'Unknown project'}, name, 404);
      const delay = delays.get(project) || 0;
      if (delay) { setTimeout(() => { if (!res.destroyed) send(res, body, `${name}:${project}`); }, delay); return; }
      return send(res, body, `${name}:${project}`);
    }
    case '/v1/meetings': return send(res, meetingsResponse(url, meetings), name);
    case '/v1/meeting-summaries': return send(res, meetingsResponse(url, meetingSummaries), name);
    case '/__e2e/metrics': return send(res, {calls: counts, bytes});
    case '/__e2e/delay-project': {
      if (req.method !== 'POST') return send(res, {detail: 'POST required'}, undefined, 405);
      delays.set(url.searchParams.get('name'), Number(url.searchParams.get('ms')) || 0);
      return send(res, {ok: true});
    }
    default: if (staticAsset(url, res)) return;
      return send(res, {detail: `fixture route not found: ${url.pathname}`}, undefined, 404);
  }
});
server.listen(0, '127.0.0.1', () => console.log(`UX_PORT=${server.address().port}`));
