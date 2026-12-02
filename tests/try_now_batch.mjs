#!/usr/bin/env node
/**
 * try_now_batch.mjs — 50-attempt validator against Oz Forensics Try Now.
 *
 * Runs N sequential attempts of patched Chromium + .mpX clip against
 * https://www.ozforensics.com/trynow. Aggregates verdicts and per-reason
 * breakdown. Writes results/try_now_batch_<N>.json.
 *
 * This is the PHASE 3 acceptance test: a batch >= 80 % success means
 * patches work, proceed to BLS. 80-89 % means iterate on the top failing
 * reason. < 80 % means triage.
 *
 * Usage:
 *   node tests/try_now_batch.mjs --count 50 --clip-dir /clips/face-01 \
 *       --audio /audio/room.wav
 *
 * Requires: patched Chromium at $CHROMIUM_BIN. No proxy needed for Try Now.
 */

import { spawn } from 'node:child_process';
import { mkdir, writeFile, readFile } from 'node:fs/promises';
import { existsSync, readdirSync } from 'node:fs';
import { createServer } from 'node:net';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';
import { parseArgs } from 'node:util';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const RESULTS = join(ROOT, 'results');
const CHROMIUM_BIN = process.env.CHROMIUM_BIN
  || join(process.env.HOME, 'chromium-build', 'src', 'out', 'Release', 'chrome');
const WATCHER = join(ROOT, 'scripts', 'verdict_watcher.mjs');

const { values } = parseArgs({
  options: {
    count:     { type: 'string', default: '50' },
    'clip-dir': { type: 'string' },
    audio:     { type: 'string', default: '' },
    target:    { type: 'string', default: 'https://www.ozforensics.com/trynow' },
    timeout:   { type: 'string', default: '90' },
  },
});

if (!values['clip-dir']) {
  console.error('--clip-dir required');
  process.exit(2);
}

const COUNT = Number(values.count);
const TIMEOUT_S = Number(values.timeout);

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
  });
}

function listClips(dir) {
  return readdirSync(dir).filter(f => f.endsWith('.mpx')).map(f => join(dir, f));
}

async function readLastSessions(n) {
  const file = join(RESULTS, 'sessions.jsonl');
  if (!existsSync(file)) return [];
  const txt = await readFile(file, 'utf8');
  const rows = txt.split('\n').filter(Boolean).slice(-n);
  return rows.map(l => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
}

async function runOne(idx, clips) {
  const clip = clips[idx % clips.length];
  const port = await freePort();
  const sessionId = `try-now-${idx}-${Date.now()}`;
  const profile = `/tmp/try-now-profile-${idx}-${Date.now()}`;

  const env = { ...process.env, CHROME_FAKE_VIDEO_SRC: clip };
  if (values.audio) env.CHROME_FAKE_AUDIO_SRC = values.audio;

  console.log(`[batch] attempt ${idx+1}/${COUNT} clip=${clip.split('/').pop()}`);
  const chrome = spawn(CHROMIUM_BIN, [
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--no-default-browser-check',
    values.target,
  ], { env, stdio: 'ignore' });

  await sleep(2000);

  const watcher = spawn('node', [
    WATCHER, '--port', String(port),
    '--session-id', sessionId,
    '--timeout', String(TIMEOUT_S),
  ], { stdio: 'inherit' });

  await new Promise(r => watcher.once('exit', r));

  chrome.kill('SIGTERM');
  await sleep(500);

  // Find the session row we just wrote.
  const recent = await readLastSessions(5);
  return recent.find(r => r.id === sessionId) || { id: sessionId, verdict: null };
}

async function main() {
  await mkdir(RESULTS, { recursive: true });

  const clips = listClips(values['clip-dir']);
  if (clips.length === 0) {
    console.error(`[batch] no .mpx clips in ${values['clip-dir']}`);
    process.exit(2);
  }

  const results = [];
  for (let i = 0; i < COUNT; i++) {
    try {
      const r = await runOne(i, clips);
      results.push(r);
    } catch (e) {
      console.error('[batch] attempt failed', i, e);
      results.push({ idx: i, error: e.message });
    }
    await sleep(3000);
  }

  // Aggregate.
  const verdictCounts = {};
  const reasonCounts = {};
  let pass = 0, total = results.length;
  for (const r of results) {
    const v = r.verdict || 'NO_VERDICT';
    verdictCounts[v] = (verdictCounts[v] || 0) + 1;
    if (r.reason_code) {
      reasonCounts[r.reason_code] = (reasonCounts[r.reason_code] || 0) + 1;
    }
    if (/^(PASSED|OK|SUCCESS|PROCESSED|APPROVED)$/i.test(v)) pass++;
  }
  const rate = pass / Math.max(1, total);

  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const report = {
    ts: new Date().toISOString(),
    target: values.target,
    count: total,
    passed: pass,
    success_rate: rate,
    verdict_counts: verdictCounts,
    reason_counts: reasonCounts,
    results,
  };
  const path = join(RESULTS, `try_now_batch_${stamp}.json`);
  await writeFile(path, JSON.stringify(report, null, 2));

  console.log('');
  console.log(`=== Try Now batch complete ===`);
  console.log(`attempts: ${total}`);
  console.log(`passed:   ${pass}`);
  console.log(`rate:     ${(rate*100).toFixed(1)}%`);
  console.log(`verdicts: ${JSON.stringify(verdictCounts)}`);
  console.log(`reasons:  ${JSON.stringify(reasonCounts)}`);
  console.log(`report:   ${path}`);

  if (rate >= 0.9) console.log('→ PHASE 4 decision: PASS, proceed to BLS batch');
  else if (rate >= 0.8) console.log('→ PHASE 4 decision: close call, iterate on top reason');
  else console.log('→ PHASE 4 decision: triage, write TRIAGE doc');
}

main().catch(e => { console.error(e); process.exit(1); });
