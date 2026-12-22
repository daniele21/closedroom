#!/usr/bin/env node
import { spawn } from 'node:child_process';
import path from 'node:path';
import './test_browser_fixture_locale.mjs';

const root = path.resolve(process.cwd());
const canonicalEvidenceRoot = path.resolve(
  process.env.CLOSEDROOM_BROWSER_E2E_EVIDENCE
    || path.join(root, 'dist/evidence/browser-meeting-ui'),
);

const journeys = [
  { script: 'scripts/browser_activities_e2e.mjs', env: {} },
  {
    script: 'scripts/browser_call_overlay_screenshot_e2e.mjs',
    env: {
      CLOSEDROOM_CALL_SCREENSHOT_E2E_EVIDENCE:
        process.env.CLOSEDROOM_CALL_SCREENSHOT_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'call-screenshot'),
    },
  },
  {
    script: 'scripts/browser_saved_meeting_e2e.mjs',
    env: {},
  },
  {
    script: 'scripts/browser_meeting_preparation_e2e.mjs',
    env: {
      CLOSEDROOM_PREPARATION_E2E_EVIDENCE:
        process.env.CLOSEDROOM_PREPARATION_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'preparation'),
    },
  },
  {
    script: 'scripts/browser_meeting_note_edit_e2e.mjs',
    env: {
      CLOSEDROOM_NOTE_EDIT_E2E_EVIDENCE:
        process.env.CLOSEDROOM_NOTE_EDIT_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'note-edit'),
    },
  },
  {
    script: 'scripts/browser_archive_search_e2e.mjs',
    env: {
      CLOSEDROOM_ARCHIVE_SEARCH_E2E_EVIDENCE:
        process.env.CLOSEDROOM_ARCHIVE_SEARCH_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'archive-search'),
    },
  },
  {
    script: 'scripts/browser_record_while_ai_busy_e2e.mjs',
    env: {
      CLOSEDROOM_RECORD_WHILE_AI_BUSY_E2E_EVIDENCE:
        process.env.CLOSEDROOM_RECORD_WHILE_AI_BUSY_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'record-while-ai-busy'),
    },
  },
  {
    script: 'scripts/browser_record_while_ai_busy_e2e.mjs',
    env: {
      CLOSEDROOM_MEETING_DETECTION_E2E: '1',
      CLOSEDROOM_RECORD_WHILE_AI_BUSY_E2E_EVIDENCE:
        process.env.CLOSEDROOM_MEETING_DETECTION_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'meeting-detection-start'),
    },
  },
  {
    script: 'scripts/browser_workspace_coherence_e2e.mjs',
    env: {
      CLOSEDROOM_WORKSPACE_COHERENCE_E2E_EVIDENCE:
        process.env.CLOSEDROOM_WORKSPACE_COHERENCE_E2E_EVIDENCE
        || path.join(canonicalEvidenceRoot, 'workspace-coherence'),
    },
  },
];

async function runJourney({ script, env }) {
  const child = spawn(process.execPath, [script], {
    cwd: root,
    env: { ...process.env, ...env },
    stdio: 'inherit',
  });
  const code = await new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('exit', resolve);
  });
  if (code !== 0) {
    throw new Error(`${script} exited with code ${code}`);
  }
}

const failures = [];
for (const journey of journeys) {
  try {
    await runJourney(journey);
  } catch (error) {
    failures.push({ script: journey.script, detection: journey.env.CLOSEDROOM_MEETING_DETECTION_E2E === '1', error: String(error.message || error) });
  }
}
if (failures.length) {
  console.error(JSON.stringify({ status: 'FAIL', passed: journeys.length - failures.length, total: journeys.length, failures }));
  process.exitCode = 1;
} else {
  console.log(`PASS all ${journeys.length} browser FULL_MEDIA journeys`);
}
