#!/usr/bin/env node
import { pinWebDriverFixtureLocale } from './ux_flows/browser_locale.mjs';
import { spawn } from 'node:child_process';
import http from 'node:http';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import net from 'node:net';
import path from 'node:path';

const VIDEO_FPS = 4;
const root = path.resolve(process.cwd());
const evidenceRoot = path.resolve(
  process.env.CLOSEDROOM_WORKSPACE_COHERENCE_E2E_EVIDENCE
    || path.join(root, 'dist/evidence/browser-meeting-ui/workspace-coherence'),
);
const sourceRevision = process.env.E2E_SOURCE_REVISION || 'unknown';
const checkpoints = [];
let frameIndex = 0;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function launch(command, args, options) {
  const child = spawn(command, args, options);
  child.startError = null;
  child.on('error', (error) => { child.startError = error; });
  return child;
}

async function freePort() {
  return await new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}


async function startSettingsFixture(port) {
  const brandMark = await fsp.readFile(
    path.join(root, 'design/assets/brand/closedroom-microphone-mark.png'),
  );
  let refreshCount = 0;
  const settings = {
    transcriptions_dir: '/tmp/closedroom-transcriptions',
    recordings_dir: '/tmp/closedroom-recordings',
    storage_preference: 'local',
    storage_effective_mode: 'local',
    storage_capability: 'preparation_only',
    gcs_project_id: '',
    gcs_bucket_name: '',
    gcs_region: 'europe-west8',
    gcs_configuration_complete: false,
    audio_local_retention_days: 14,
    audio_auto_cleanup_enabled: false,
    asr_provider: 'local',
    speechmatics_region: 'eu',
    speechmatics_model: 'enhanced',
    speechmatics_diarization: 'speaker',
    speechmatics_timeout_seconds: 900,
    speechmatics_poll_interval_seconds: 5,
    gemini_model: 'gemini-3.5-flash',
    llm_provider: 'mock',
    default_model: '',
    default_language: 'it',
    default_task: 'transcribe',
    default_temperature: 0,
    default_word_timestamps: false,
    default_condition_on_previous: false,
    local_llm_mode: 'disabled',
    local_llm_url: 'http://127.0.0.1:8080',
    local_llm_model: 'nemotron-nano-4b-q8',
    local_llm_quality_preset: 'balanced',
    local_llm_temperature: null,
    local_llm_reasoning: 'auto',
    local_llm_max_output_tokens: null,
    local_llm_json_mode: true,
    local_llm_model_path: '',
    local_llm_model_paths: {},
    meeting_auto_analysis: false,
    meeting_default_pipeline: 'meeting_default',
    speaker_diarization_enabled: false,
    visual_intelligence_enabled: false,
  };

  const menuBarPayload = () => ({
    available: true,
    visible: true,
    icon_loaded: true,
    state: 'idle',
    icon_asset: 'design/assets/brand/closedroom-microphone-mark.png',
    repair_count: refreshCount,
    last_error: null,
  });

  const server = http.createServer((request, response) => {
    const pathname = new URL(request.url || '/', `http://127.0.0.1:${port}`).pathname;
    const sendJson = (status, payload) => {
      const body = Buffer.from(JSON.stringify(payload));
      response.writeHead(status, {
        'content-type': 'application/json; charset=utf-8',
        'content-length': String(body.length),
      });
      response.end(body);
    };

    if (request.method === 'GET' && pathname === '/health') {
      return sendJson(200, { ok: true, app_name: 'ClosedRoom', default_model: '' });
    }
    if (request.method === 'GET' && pathname === '/v1/session') {
      return sendJson(200, { ok: true });
    }
    if (request.method === 'GET' && ['/v1/project-summaries','/v1/meeting-summaries'].includes(pathname)) {
      return sendJson(200, {items: []});
    }
    if (request.method === 'GET' && pathname === '/v1/settings') {
      return sendJson(200, settings);
    }
    if (request.method === 'POST' && pathname === '/v1/settings') {
      let raw = '';
      request.on('data', (chunk) => { raw += chunk; });
      request.on('end', () => {
        try {
          const patch = JSON.parse(raw);
          if (patch.storage_preference !== 'local' && patch.storage_preference !== 'gcs') {
            return sendJson(400, { detail: 'Unsupported storage_preference' });
          }
          if (patch.audio_auto_cleanup_enabled !== false) {
            return sendJson(400, { detail: 'Automatic audio cleanup remains disabled' });
          }
          Object.assign(settings, patch);
          settings.storage_effective_mode = 'local';
          settings.storage_capability = 'preparation_only';
          settings.gcs_configuration_complete = Boolean(settings.gcs_project_id && settings.gcs_bucket_name);
          return sendJson(200, settings);
        } catch {
          return sendJson(400, { detail: 'Invalid settings fixture request' });
        }
      });
      return;
    }
    if (request.method === 'GET' && pathname === '/v1/runtime/services/llm') {
      return sendJson(200, { name: 'llm', status: 'stopped', mode: 'disabled' });
    }
    if (request.method === 'GET' && pathname === '/v1/system/accessibility') {
      return sendJson(200, { available: true, trusted: true, required_for: [] });
    }
    if (request.method === 'GET' && pathname === '/v1/system/menubar') {
      return sendJson(200, menuBarPayload());
    }
    if (request.method === 'POST' && pathname === '/v1/system/menubar/refresh') {
      refreshCount += 1;
      return sendJson(200, menuBarPayload());
    }
    if (request.method === 'GET' && pathname === '/brand/closedroom-microphone-mark.png') {
      response.writeHead(200, {
        'content-type': 'image/png',
        'content-length': String(brandMark.length),
        'cache-control': 'no-store',
      });
      return response.end(brandMark);
    }
    return sendJson(404, { detail: `fixture route not found: ${request.method} ${pathname}` });
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', resolve);
  });

  return {
    close: () => new Promise((resolve) => server.close(resolve)),
    getRefreshCount: () => refreshCount,
    getStorageSettings: () => ({ ...settings }),
  };
}

async function portReady(port) {
  return await new Promise((resolve) => {
    const socket = net.createConnection({ host: '127.0.0.1', port });
    socket.once('connect', () => { socket.destroy(); resolve(true); });
    socket.once('error', () => resolve(false));
    socket.setTimeout(500, () => { socket.destroy(); resolve(false); });
  });
}

async function waitPort(port, timeoutMs = 15000, child = null) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (child?.startError) throw child.startError;
    if (child && child.exitCode !== null) throw new Error(`process exited before port ${port} was ready: ${child.exitCode}`);
    if (await portReady(port)) return;
    await sleep(100);
  }
  throw new Error(`port ${port} did not become ready`);
}

function findChromeDriver() {
  const candidates = [
    process.env.CHROMEWEBDRIVER,
    '/usr/local/share/chromedriver-mac-arm64/chromedriver',
    '/usr/local/share/chromedriver-mac-x64/chromedriver',
  ].filter(Boolean);
  for (const candidate of candidates) {
    for (const option of [candidate, path.join(candidate, 'chromedriver')]) {
      try {
        if (!fs.statSync(option).isFile()) continue;
        fs.accessSync(option, fs.constants.X_OK);
        return option;
      } catch {}
    }
  }
  throw new Error('chromedriver executable not found on browser-macos-arm64-ci runner');
}

async function webdriver(port, method, pathname, payload) {
  const response = await fetch(`http://127.0.0.1:${port}${pathname}`, {
    method,
    headers: { 'content-type': 'application/json; charset=utf-8' },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const parsed = await response.json();
  if (!response.ok || parsed?.value?.error) {
    throw new Error(`WebDriver ${response.status}: ${JSON.stringify(parsed).slice(0, 1000)}`);
  }
  return parsed.value;
}

class Browser {
  constructor(port) {
    this.port = port;
    this.sessionId = null;
  }

  async start() {
    const value = await webdriver(this.port, 'POST', '/session', {
      capabilities: {
        alwaysMatch: {
          browserName: 'chrome',
          'goog:chromeOptions': {
            ...(process.env.CI_CHROME_BINARY ? { binary: process.env.CI_CHROME_BINARY } : {}),
            args: [
              '--headless=new',
              '--disable-gpu',
              '--hide-scrollbars',
              '--window-size=1440,1000',
              '--force-device-scale-factor=1',
              '--disable-background-networking',
              '--disable-default-apps',
            ],
          },
        },
      },
    });
    this.sessionId = value.sessionId;
    await pinWebDriverFixtureLocale(webdriver, this.port, this.sessionId);
  }

  p(suffix) {
    return `/session/${this.sessionId}${suffix}`;
  }

  async close() {
    if (!this.sessionId) return;
    try { await webdriver(this.port, 'DELETE', this.p('')); } catch {}
    this.sessionId = null;
  }

  async navigate(url) {
    await webdriver(this.port, 'POST', this.p('/url'), { url });
  }

  async execute(script) {
    return await webdriver(this.port, 'POST', this.p('/execute/sync'), { script, args: [] });
  }

  async setWindow(width, height) {
    await webdriver(this.port, 'POST', this.p('/window/rect'), { width, height });
  }

  async click(selector) {
    const clicked = await this.execute(`
      const node = document.querySelector(${JSON.stringify(selector)});
      if (!node) return false;
      node.click();
      return true;
    `);
    if (clicked !== true) throw new Error(`element not found: ${selector}`);
  }

  async clickMeetingCardContaining(titleFragment) {
    const clicked = await this.execute(`
      const titleFragment = ${JSON.stringify(titleFragment)};
      const article = Array.from(document.querySelectorAll('article')).find((candidate) =>
        (candidate.innerText || candidate.textContent || '').includes(titleFragment)
      );
      if (!article) return false;
      const buttons = Array.from(article.querySelectorAll('button')).filter((button) => !button.disabled);
      const action = buttons.find((button) => /apri|open|analizza|analyze|trascrivi|transcribe/i.test(
        (button.innerText || button.textContent || '').trim(),
      )) || buttons.at(-1);
      if (!action) return false;
      action.click();
      return true;
    `);
    if (clicked !== true) throw new Error(`meeting card action not found: ${titleFragment}`);
  }

  async clickMenuItemContaining(labels) {
    const clicked = await this.execute(`
      const labels = ${JSON.stringify(labels)}.map((label) => label.toLocaleLowerCase());
      const node = Array.from(document.querySelectorAll('#app-settings-menu [role="menuitem"]')).find((candidate) => {
        const text = (candidate.innerText || candidate.textContent || '').trim().toLocaleLowerCase();
        return labels.some((label) => text.includes(label));
      });
      if (!node) return false;
      node.click();
      return true;
    `);
    if (clicked !== true) throw new Error(`menu item not found: ${labels.join(', ')}`);
  }

  async screenshot(destination) {
    const data = await webdriver(this.port, 'GET', this.p('/screenshot'));
    await fsp.mkdir(path.dirname(destination), { recursive: true });
    await fsp.writeFile(destination, Buffer.from(data, 'base64'));
  }
}

async function frame(browser, source) {
  const destination = path.join(evidenceRoot, 'frames', `frame-${String(frameIndex++).padStart(4, '0')}.png`);
  await fsp.mkdir(path.dirname(destination), { recursive: true });
  if (source) await fsp.copyFile(source, destination);
  else await browser.screenshot(destination);
}

async function checkpoint(browser, name, holdFrames = VIDEO_FPS) {
  const destination = path.join(evidenceRoot, 'screenshots', `${name}.png`);
  await browser.screenshot(destination);
  checkpoints.push({ name, screenshot: path.relative(evidenceRoot, destination) });
  for (let index = 0; index < holdFrames; index += 1) await frame(browser, destination);
}

async function waitUntil(browser, description, script, timeoutMs = 8000, record = false) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await browser.execute(script)) return;
    if (record) await frame(browser);
    await sleep(160);
  }
  throw new Error(`timed out waiting for ${description}`);
}

async function renderVideo() {
  const videoPath = path.join(evidenceRoot, 'video', 'workspace-coherence.mp4');
  await fsp.mkdir(path.dirname(videoPath), { recursive: true });
  const process = launch(
    'ffmpeg',
    [
      '-hide_banner', '-loglevel', 'error', '-y',
      '-framerate', String(VIDEO_FPS),
      '-i', path.join(evidenceRoot, 'frames', 'frame-%04d.png'),
      '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2',
      '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
      videoPath,
    ],
    { stdio: 'inherit' },
  );
  const code = await new Promise((resolve, reject) => {
    process.once('error', reject);
    process.once('exit', resolve);
  });
  if (code !== 0) throw new Error(`ffmpeg exited ${code}`);
  if (!(await fsp.stat(videoPath)).size) throw new Error('workspace coherence video is empty');
  return path.relative(evidenceRoot, videoPath);
}

async function stop(process) {
  if (!process || process.exitCode !== null) return;
  process.kill('SIGTERM');
  await Promise.race([new Promise((resolve) => process.once('exit', resolve)), sleep(5000)]);
  if (process.exitCode === null) process.kill('SIGKILL');
}

if (process.argv.includes('--fixture-only')) {
  const { holdFixture } = await import('./ux_flows/fixture.mjs');
  const port = await freePort();
  await startSettingsFixture(port);
  await holdFixture(port);
}

await fsp.rm(evidenceRoot, { recursive: true, force: true });
await fsp.mkdir(path.join(evidenceRoot, 'logs'), { recursive: true });
const vitePort = await freePort();
const driverPort = await freePort();
const fixturePort = await freePort();
const viteLog = fs.openSync(path.join(evidenceRoot, 'logs/vite.log'), 'w');
const driverLog = fs.openSync(path.join(evidenceRoot, 'logs/chromedriver.log'), 'w');
let vite;
let driver;
let browser;
let settingsFixture;
let video = null;
let error = null;
const observations = {};

try {
  settingsFixture = await startSettingsFixture(fixturePort);
  vite = launch(
    'pnpm',
    ['exec', 'vite', '--host', '127.0.0.1', '--port', String(vitePort), '--strictPort'],
    {
      cwd: path.join(root, 'frontend'),
      env: { ...process.env, BACKEND_PORT: String(fixturePort) },
      stdio: ['ignore', viteLog, viteLog],
    },
  );
  await waitPort(vitePort, 15000, vite);

  driver = launch(
    findChromeDriver(),
    [`--port=${driverPort}`, '--allowed-ips=127.0.0.1'],
    { cwd: root, stdio: ['ignore', driverLog, driverLog] },
  );
  await waitPort(driverPort, 10000, driver);

  browser = new Browser(driverPort);
  await browser.start();
  await browser.navigate(`http://127.0.0.1:${vitePort}/?demo=true#home`);
  await waitUntil(
    browser,
    'Today demo workspace',
    "return document.querySelector('[data-workspace-page=\"home\"]') && document.body.innerText.includes('Product sync');",
    30000,
    true,
  );

  observations.wideHome = await browser.execute(`
    const rail = document.querySelector('.workspace-rail');
    const home = document.querySelector('[data-tour="nav-home"]');
    const projects = document.querySelector('[data-tour="nav-projects"]');
    const shell = document.querySelector('.workspace-shell');
    const railRect = rail?.getBoundingClientRect();
    const brandImages = Array.from(document.querySelectorAll('.workspace-brand .brand-logo'));
    const brandImageLoaded = brandImages.some((image) => image.complete && image.naturalWidth > 0);
    const brandFallbackVisible = Boolean(document.querySelector('[data-brand-logo-fallback="true"]'));
    const todayFilters = document.querySelector('[data-tour="today-summary"]');
    const todayMeetings = document.querySelector('[data-tour="today-meetings"]');
    const todayDigest = document.querySelector('[data-today-digest="true"]');
    return {
      page: document.querySelector('.workspace-content')?.getAttribute('data-workspace-page'),
      homeCurrent: home?.getAttribute('aria-current'),
      projectsCurrent: projects?.getAttribute('aria-current'),
      railWidth: railRect?.width || 0,
      railHeight: railRect?.height || 0,
      shellColumns: shell ? getComputedStyle(shell).gridTemplateColumns : '',
      railPosition: rail ? getComputedStyle(rail).position : '',
      brandImageLoaded,
      brandFallbackVisible,
      todayMeetingsPresent: Boolean(todayMeetings),
      todayCompactFilters: Boolean(todayFilters && todayFilters.getBoundingClientRect().height < 180),
      todayDigestAfterMeetings: Boolean(todayMeetings && (!todayDigest ||
        (todayMeetings.compareDocumentPosition(todayDigest) & Node.DOCUMENT_POSITION_FOLLOWING))),
      todayDigestDisclosedOnlyOnDemand: !todayDigest || !todayDigest.open,
    };
  `);
  if (observations.wideHome.page !== 'home' || observations.wideHome.homeCurrent !== 'page') {
    throw new Error(`Today navigation hierarchy is not active: ${JSON.stringify(observations.wideHome)}`);
  }
  if (observations.wideHome.railWidth < 200 || !String(observations.wideHome.shellColumns).includes('236px')) {
    throw new Error(`wide workspace rail is not stable: ${JSON.stringify(observations.wideHome)}`);
  }
  if (!observations.wideHome.brandImageLoaded && !observations.wideHome.brandFallbackVisible) {
    throw new Error(`ClosedRoom brand mark is not visible: ${JSON.stringify(observations.wideHome)}`);
  }
  if (!observations.wideHome.todayMeetingsPresent || !observations.wideHome.todayCompactFilters
    || !observations.wideHome.todayDigestAfterMeetings || !observations.wideHome.todayDigestDisclosedOnlyOnDemand) {
    throw new Error(`Today must prioritize meeting retrieval ahead of derived digest: ${JSON.stringify(observations.wideHome)}`);
  }
  await checkpoint(browser, '01-wide-today');

  await browser.clickMeetingCardContaining('Product sync');
  await waitUntil(
    browser,
    'Meeting workspace ready',
    `return document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'meeting'
      && Boolean(document.querySelector('#meeting-tab-transcript'))
      && Boolean(document.querySelector('#meeting-tab-analysis'));`,
    10000,
    true,
  );
  observations.meeting = await browser.execute(`
    return {
      page: document.querySelector('.workspace-content')?.getAttribute('data-workspace-page'),
      homeCurrent: document.querySelector('[data-tour="nav-home"]')?.getAttribute('aria-current'),
      hasTranscriptTab: Boolean(document.querySelector('#meeting-tab-transcript')),
      hasAnalysisTab: Boolean(document.querySelector('#meeting-tab-analysis')),
    };
  `);
  if (observations.meeting.homeCurrent !== 'page' || !observations.meeting.hasTranscriptTab || !observations.meeting.hasAnalysisTab) {
    throw new Error(`Meeting did not remain inside Today workspace: ${JSON.stringify(observations.meeting)}`);
  }
  await checkpoint(browser, '02-meeting-child-of-today');

  // Historical recording-detail bookmarks must show the same saved Meeting.
  const canonicalMeetingHash = await browser.execute("return window.location.hash;");
  const savedMeetingId = String(canonicalMeetingHash).startsWith('#meeting/')
    ? String(canonicalMeetingHash).slice('#meeting/'.length)
    : '';
  if (!savedMeetingId) throw new Error(`Unable to identify canonical Meeting route: ${canonicalMeetingHash}`);
  await browser.navigate(`http://127.0.0.1:${vitePort}/?demo=true#recording/${savedMeetingId}`);
  await waitUntil(
    browser,
    'legacy saved recording redirects to Meeting',
    `return window.location.hash === '#meeting/${savedMeetingId}'
      && document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'meeting'
      && Boolean(document.querySelector('#meeting-tab-transcript'));`,
    10000,
    true,
  );
  observations.legacyRecordingAlias = await browser.execute(`
    return {
      hash: window.location.hash,
      page: document.querySelector('.workspace-content')?.getAttribute('data-workspace-page'),
      primaryNavCurrent: document.querySelector('[data-tour="nav-home"]')?.getAttribute('aria-current'),
    };
  `);
  if (observations.legacyRecordingAlias.primaryNavCurrent !== 'page') {
    throw new Error(`Legacy saved recording left the canonical Meeting hierarchy: ${JSON.stringify(observations.legacyRecordingAlias)}`);
  }
  await checkpoint(browser, '02a-legacy-recording-alias');

  // The workspace fixture is demo read-only. Seed a persisted view to verify
  // rehydration on both mount and Meeting return, not demo-mode writes.
  await browser.execute(`
    sessionStorage.setItem('closedroom.projects.view', JSON.stringify({
      name: 'ClosedRoom Beta Launch', range: { mode: 'all' },
      query: 'ClosedRoom', showAll: true,
    }));
  `);

  await browser.click('[data-tour="nav-projects"]');
  await waitUntil(
    browser,
    'Projects workspace',
    "return document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'projects' && document.body.innerText.includes('ClosedRoom Beta Launch');",
    10000,
    true,
  );
  observations.projects = await browser.execute(`
    return {
      projectsCurrent: document.querySelector('[data-tour="nav-projects"]')?.getAttribute('aria-current'),
      homeCurrent: document.querySelector('[data-tour="nav-home"]')?.getAttribute('aria-current'),
      hasProjectSidebar: Boolean(document.querySelector('[data-tour="project-sidebar"]')),
    };
  `);
  if (observations.projects.projectsCurrent !== 'page' || observations.projects.homeCurrent === 'page') {
    throw new Error(`Projects navigation hierarchy is not exclusive: ${JSON.stringify(observations.projects)}`);
  }
  // A project is a collection of Meetings, not a blocking analytics dashboard.
  // Verify hierarchy and absence of simulated AI progress in the assembled browser.
  observations.projectMeetingFirst = await browser.execute(`
    const timeline = document.querySelector('[data-tour="project-timeline"]');
    const status = document.querySelector('[data-tour="project-status"]');
    const openButtons = Array.from(timeline?.querySelectorAll('button') || []).filter(
      (button) => /^(Open|Apri)$/i.test((button.textContent || '').trim())
    );
    return {
      timelinePresent: Boolean(timeline),
      meetingRows: openButtons.length,
      timelineBeforeStatus: Boolean(
        timeline && status && (timeline.compareDocumentPosition(status) & Node.DOCUMENT_POSITION_FOLLOWING)
      ),
      simulatedProgress: Boolean(document.querySelector('[role="progressbar"][aria-valuenow="62"]')),
      duplicateTranscribeButtons: Array.from(timeline?.querySelectorAll('button') || []).filter(
        (button) => /^(Transcribe|Trascrivi)$/i.test((button.textContent || '').trim())
      ).length,
    };
  `);
  if (!observations.projectMeetingFirst.timelinePresent
    || observations.projectMeetingFirst.meetingRows === 0
    || !observations.projectMeetingFirst.timelineBeforeStatus
    || observations.projectMeetingFirst.simulatedProgress
    || observations.projectMeetingFirst.duplicateTranscribeButtons > 0) {
    throw new Error(`Project meeting-first contract failed: ${JSON.stringify(observations.projectMeetingFirst)}`);
  }
  await checkpoint(browser, '03-projects-container');

  observations.initialProjectSearch = await browser.execute(`
    return document.querySelector('[data-tour="project-sidebar"] input')?.value;
  `);
  if (observations.initialProjectSearch !== 'ClosedRoom') {
    throw new Error('Seeded Project search was not restored when Projects opened');
  }


  const openedProjectMeeting = await browser.execute(`
    const timeline = document.querySelector('[data-tour="project-timeline"]');
    const open = Array.from(timeline?.querySelectorAll('button') || []).find((button) =>
      /^(Open|Apri)$/i.test((button.textContent || '').trim())
    );
    if (!open) return false;
    open.click();
    return true;
  `);
  if (!openedProjectMeeting) throw new Error('Project meeting timeline lacked an Open action');
  await waitUntil(
    browser,
    'Meeting from project preserves project hierarchy',
    `return document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'meeting'
      && document.querySelector('[data-tour="nav-projects"]')?.getAttribute('aria-current') === 'page';`,
    10000,
    true,
  );
  observations.meetingFromProjects = await browser.execute(`
    const workspace = document.querySelector('[data-workspace-page="meeting"]');
    const back = workspace?.querySelector('section button');
    return {
      projectsCurrent: document.querySelector('[data-tour="nav-projects"]')?.getAttribute('aria-current'),
      backLabel: back?.textContent?.trim() || '',
    };
  `);
  if (!/Projects|Progetti/.test(observations.meetingFromProjects.backLabel)) {
    throw new Error(`Meeting did not offer return to its project: ${JSON.stringify(observations.meetingFromProjects)}`);
  }
  await checkpoint(browser, '03a-project-meeting-context');

  await browser.execute(`
    const back = document.querySelector('[data-workspace-page="meeting"] section button');
    if (back) back.click();
    return Boolean(back);
  `);
  await waitUntil(
    browser,
    'Return to selected Project',
    `return document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'projects'
      && document.querySelector('[data-tour="nav-projects"]')?.getAttribute('aria-current') === 'page'
      && document.querySelector('[data-tour="project-situation"]')?.textContent?.includes('ClosedRoom Beta Launch');`,
    10000,
    true,
  );
  await checkpoint(browser, '03b-project-return-preserved');
  observations.returnedProjectSearch = await browser.execute(`
    const field = document.querySelector('[data-tour="project-sidebar"] input');
    return {
      field: field?.value,
      stored: JSON.parse(sessionStorage.getItem('closedroom.projects.view') || '{}').query,
    };
  `);
  if (observations.returnedProjectSearch.field !== 'ClosedRoom'
    || observations.returnedProjectSearch.stored !== 'ClosedRoom') {
    throw new Error('Project search was lost after meeting return: ' + JSON.stringify(observations.returnedProjectSearch));
  }


  // Job state remains shell-owned, but its entry point is a utility, not a third peer page.
  const activityUtility = await browser.execute(`
    const primary = document.querySelector('.workspace-primary-nav');
    const utility = document.querySelector('[data-tour="utility-activities"]');
    return {
      utilityFound: Boolean(utility),
      duplicatedInPrimary: Boolean(primary?.querySelector('[data-tour="nav-activities"]')),
      utilityLabel: utility?.getAttribute('aria-label') || ''
    };
  `);
  if (!activityUtility.utilityFound || activityUtility.duplicatedInPrimary || !activityUtility.utilityLabel) {
    throw new Error(`Activity utility was not placed correctly: ${JSON.stringify(activityUtility)}`);
  }
  await browser.click('[data-tour="utility-activities"]');
  await waitUntil(
    browser,
    'Activity utility opens canonical job page',
    `return document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'activities'
      && Boolean(document.querySelector('[data-activities-page]'))
      && document.querySelector('[data-tour="utility-activities"]')?.getAttribute('aria-current') === 'page';`,
    10000,
    true,
  );
  await checkpoint(browser, '03c-activity-utility');
  await browser.click('[data-tour="nav-projects"]');
  await waitUntil(browser, 'Project navigation after activity', `return document.querySelector('.workspace-content')?.getAttribute('data-workspace-page') === 'projects';`, 10000);


  // Keyboard entry and exit must preserve the current page and trigger focus.
  for (const [key, index] of [['ArrowDown', 0], ['ArrowUp', -1]]) {
    await browser.execute(`
      const trigger = document.querySelector('.workspace-settings-trigger');
      trigger.focus();
      trigger.dispatchEvent(new KeyboardEvent('keydown', { key: '${key}', bubbles: true }));
    `);
    await waitUntil(browser, 'focus menu edge', `
      const items = Array.from(document.querySelectorAll('#app-settings-menu button[role^="menuitem"]:enabled'));
      return items.at(${index}) === document.activeElement
        && document.querySelectorAll('#app-settings-menu [role="menuitemradio"][aria-checked="true"]').length === 1
        && Boolean(document.querySelector('#app-settings-menu [role="menuitemcheckbox"][aria-checked]'));
    `, 5000);
    await browser.execute("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));");
    await waitUntil(browser, 'restore menu trigger', `
      return !document.querySelector('#app-settings-menu')
        && document.activeElement.matches('.workspace-settings-trigger')
        && document.querySelector('.workspace-content')?.dataset.workspacePage === 'projects';
    `, 5000);
  }

  const themeBefore = await browser.execute("return document.documentElement.getAttribute('data-theme');");
  await browser.click('.workspace-settings-trigger');
  await waitUntil(browser, 'workspace utility menu', "return Boolean(document.querySelector('#app-settings-menu'));", 5000);
  await browser.clickMenuItemContaining(['Tema', 'Theme']);
  const themeAfter = await browser.execute("return document.documentElement.getAttribute('data-theme');");
  if (themeBefore === themeAfter) throw new Error(`theme utility did not change theme: ${themeBefore}`);
  await checkpoint(browser, '04-theme-continuity');

  // Theme toggling intentionally keeps the utility menu open, so continue
  // within the same menu instead of toggling it closed.
  await waitUntil(browser, 'workspace utility menu for settings', "return Boolean(document.querySelector('#app-settings-menu'));", 5000);
  await browser.clickMenuItemContaining(['Impostazioni', 'Settings']);
  await waitUntil(
    browser,
    'menu bar recovery settings',
    `return Boolean(document.querySelector('[data-settings-menubar="true"]'));`,
    10000,
    true,
  );
  await waitUntil(
    browser,
    'canonical menu bar mark preview',
    `const image = document.querySelector('[data-settings-menubar="true"] img[src="/brand/closedroom-microphone-mark.png"]');
     return Boolean(image && image.complete && image.naturalWidth > 0);`,
    5000,
    true,
  );
  observations.menuBarSettings = await browser.execute(`
    const card = document.querySelector('[data-settings-menubar="true"]');
    const image = card?.querySelector('img[src="/brand/closedroom-microphone-mark.png"]');
    const restore = Array.from(card?.querySelectorAll('button') || []).find((button) =>
      /mostra di nuovo|show again/i.test((button.innerText || button.textContent || '').trim())
    );
    const help = card?.querySelector('details');
    if (help) help.open = true;
    card?.scrollIntoView({ block: 'center' });
    return {
      present: Boolean(card),
      imageLoaded: Boolean(image && image.complete && image.naturalWidth > 0),
      activeStatus: /attiva|active/i.test(card?.innerText || card?.textContent || ''),
      restoreEnabled: Boolean(restore && !restore.disabled),
      helpVisible: Boolean(help),
      hasNotchGuidance: /notch/i.test(card?.innerText || card?.textContent || ''),
      hasManagerGuidance: /bartender|hidden bar|ice/i.test(card?.innerText || card?.textContent || ''),
    };
  `);
  if (
    !observations.menuBarSettings.present
    || !observations.menuBarSettings.imageLoaded
    || !observations.menuBarSettings.activeStatus
    || !observations.menuBarSettings.restoreEnabled
    || !observations.menuBarSettings.helpVisible
    || !observations.menuBarSettings.hasNotchGuidance
    || !observations.menuBarSettings.hasManagerGuidance
  ) {
    throw new Error(`menu bar Settings recovery is incomplete: ${JSON.stringify(observations.menuBarSettings)}`);
  }
  await checkpoint(browser, '05-menubar-settings');

  const refreshCountBefore = settingsFixture.getRefreshCount();
  const restoreClicked = await browser.execute(`
    const card = document.querySelector('[data-settings-menubar="true"]');
    const restore = Array.from(card?.querySelectorAll('button') || []).find((button) =>
      /mostra di nuovo|show again/i.test((button.innerText || button.textContent || '').trim())
    );
    if (!restore || restore.disabled) return false;
    restore.click();
    return true;
  `);
  if (!restoreClicked) throw new Error('menu bar Show again action is unavailable');
  const refreshDeadline = Date.now() + 5000;
  while (settingsFixture.getRefreshCount() <= refreshCountBefore && Date.now() < refreshDeadline) {
    await sleep(100);
  }
  if (settingsFixture.getRefreshCount() <= refreshCountBefore) {
    throw new Error('menu bar Show again did not reach the local repair endpoint');
  }
  observations.menuBarSettings.refreshRoundTrip = true;
  observations.menuBarSettings.refreshCount = settingsFixture.getRefreshCount();
  await checkpoint(browser, '06-menubar-restored');

  // Storage configuration is a user preference, not an authorization to upload.
  // Browser-level round trip must keep the effective mode local after saving GCS intent.
  await browser.click('#settings-storage-gcs');
  await waitUntil(browser, 'GCS preparation disclosure', `
    return Boolean(document.querySelector('[data-storage-gcs-preparation="true"]'))
      && document.querySelector('#settings-storage-gcs')?.checked === true;
  `);
  await checkpoint(browser, '07-gcs-preparation-selection');
  await browser.click('button[type="submit"]');
  const storageSaveDeadline = Date.now() + 10000;
  while (settingsFixture.getStorageSettings().storage_preference !== 'gcs'
      && Date.now() < storageSaveDeadline) {
    await sleep(100);
  }
  await waitUntil(browser, 'GCS preference saved with local effective mode', `
    return document.querySelector('#settings-storage-gcs')?.checked === true
      && document.querySelector('[data-storage-effective-mode="local"]') !== null
      && document.querySelector('[data-storage-gcs-preparation="true"]') !== null;
  `, 10000);
  const storedSelection = settingsFixture.getStorageSettings();
  observations.storageTarget = {
    preferred: storedSelection.storage_preference,
    effective: storedSelection.storage_effective_mode,
    capability: storedSelection.storage_capability,
    cleanupEnabled: storedSelection.audio_auto_cleanup_enabled,
  };
  if (observations.storageTarget.preferred !== 'gcs'
      || observations.storageTarget.effective !== 'local'
      || observations.storageTarget.capability !== 'preparation_only'
      || observations.storageTarget.cleanupEnabled !== false) {
    throw new Error(`storage configuration must not activate GCS: ${JSON.stringify(observations.storageTarget)}`);
  }
  await checkpoint(browser, '08-gcs-preference-saved-local-active');

  await browser.setWindow(780, 900);
  await sleep(350);
  observations.compact = await browser.execute(`
    const rail = document.querySelector('.workspace-rail');
    const railRect = rail?.getBoundingClientRect();
    return {
      width: window.innerWidth,
      railWidth: railRect?.width || 0,
      railHeight: railRect?.height || 0,
      railPosition: rail ? getComputedStyle(rail).position : '',
      newMeetingVisible: Boolean(document.querySelector('[data-tour="new-meeting-btn"]')),
      settingsVisible: Boolean(document.querySelector('.workspace-settings-trigger')),
      theme: document.documentElement.getAttribute('data-theme'),
    };
  `);
  if (observations.compact.width > 800 || observations.compact.railHeight > 100 || observations.compact.railPosition !== 'sticky') {
    throw new Error(`compact workspace did not become a bounded top bar: ${JSON.stringify(observations.compact)}`);
  }
  if (!observations.compact.newMeetingVisible || !observations.compact.settingsVisible) {
    throw new Error(`compact workspace lost primary/utility actions: ${JSON.stringify(observations.compact)}`);
  }
  if (observations.compact.theme !== themeAfter) {
    throw new Error(`compact resize lost theme continuity: ${JSON.stringify(observations.compact)}`);
  }
  await checkpoint(browser, '05-compact-window');

  await browser.setWindow(560, 820);
  await sleep(300);
  observations.narrow = await browser.execute(`
    const nav = document.querySelector('.workspace-primary-nav');
    const newMeeting = document.querySelector('[data-tour="new-meeting-btn"]');
    const settings = document.querySelector('.workspace-settings-trigger');
    const navRect = nav?.getBoundingClientRect();
    const newMeetingRect = newMeeting?.getBoundingClientRect();
    const settingsRect = settings?.getBoundingClientRect();
    const overlaps = (left, right) => Boolean(left && right)
      && left.left < right.right
      && left.right > right.left
      && left.top < right.bottom
      && left.bottom > right.top;
    return {
      width: window.innerWidth,
      navOverflow: nav ? getComputedStyle(nav).overflowX : '',
      newMeetingWidth: newMeetingRect?.width || 0,
      hasHorizontalOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
      navNewMeetingOverlap: overlaps(navRect, newMeetingRect),
      newMeetingSettingsOverlap: overlaps(newMeetingRect, settingsRect),
      theme: document.documentElement.getAttribute('data-theme'),
    };
  `);
  if (
    observations.narrow.hasHorizontalOverflow
    || observations.narrow.newMeetingWidth > 60
    || observations.narrow.navNewMeetingOverlap
    || observations.narrow.newMeetingSettingsOverlap
  ) {
    throw new Error(`narrow workspace is not bounded and non-overlapping: ${JSON.stringify(observations.narrow)}`);
  }
  if (observations.narrow.theme !== themeAfter) {
    throw new Error(`narrow resize lost theme continuity: ${JSON.stringify(observations.narrow)}`);
  }
  await checkpoint(browser, '06-narrow-window');

  video = await renderVideo();
} catch (caught) {
  error = `${caught?.name || 'Error'}: ${caught?.message || caught}`;
  if (browser) {
    try { await checkpoint(browser, '99-failure', 1); } catch {}
  }
} finally {
  if (browser) await browser.close();
  await stop(driver);
  await stop(vite);
  if (settingsFixture) await settingsFixture.close();
  fs.closeSync(viteLog);
  fs.closeSync(driverLog);
}

const manifest = {
  schema_version: 1,
  journey_id: 'coherent-macos-workspace',
  execution_environment: 'browser-macos-arm64-ci',
  fidelity_class: 'simulated_or_emulated',
  source_revision: sourceRevision,
  result: error ? 'FAIL' : 'PASS',
  observations,
  checkpoints,
  video,
  privacy_boundary: 'Deterministic in-app demo data only; captures are restricted to the headless Chrome viewport.',
  residual_fidelity_gaps: [
    'headless Chrome proves responsive workspace and menu-bar recovery semantics but not physical NSStatusItem placement in the packaged WKWebView/Cocoa app',
    'does not prove notch/menu-bar-manager visibility, VoiceOver spoken-output quality or real macOS focus-ring rendering',
    'does not exercise TCC/native capture or production MLX/Metal behavior',
  ],
  error,
};
await fsp.writeFile(path.join(evidenceRoot, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
console.log(JSON.stringify(manifest, null, 2));
if (error) process.exitCode = 1;
