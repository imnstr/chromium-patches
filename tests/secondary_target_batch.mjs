#!/usr/bin/env node
/**
 * secondary_target_batch.mjs — batch validator against a downstream service
 * that embeds the same vendor SDK as the primary target.
 *
 * Reads accounts.yaml (the same layout orchestrator.py uses) and runs one
 * attempt per account, in waves of configurable size. Differs from
 * try_now_batch.mjs:
 *   1. Each attempt uses its own account entry (authenticated session),
 *      not an anonymous page + rotating clips.
 *   2. Each attempt uses its own proxy from the per-account config.
 *   3. First run of a given user-data-dir is semi-manual — the operator
 *      signs in once, the profile stores the session cookie so subsequent
 *      runs reach the media-capture page without re-login.
 *
 * Verdicts come from the downstream service's response endpoint and are
 * classified by verdict_watcher.mjs (BLS-style + vendor-style patterns).
 *
 * Usage:
 *   node tests/secondary_target_batch.mjs --accounts accounts.yaml \
 *       --wave-size 3 --wave-interval 90
 */

import { spawn } from 'node:child_process';
import { mkdir, writeFile, readFile } from 'node:fs/promises';
import { existsSync, readdirSync } from 'node:fs';
import { createServer } from 'node:net';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';
import { parseArgs } from 'node:util';
import yaml from 'yaml';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const RESULTS = join(ROOT, 'results');
const CHROMIUM_BIN = process.env.CHROMIUM_BIN
  || join(process.env.HOME, 'chromium-build', 'src', 'out', 'Release', 'chrome');
const WATCHER = join(ROOT, 'scripts', 'verdict_watcher.mjs');

const { values } = parseArgs({
  options: {
    accounts:        { type: 'string' },
    'wave-size':     { type: 'string', default: '3' },
    'wave-interval': { type: 'string', default: '90' },
    timeout:         { type: 'string', default: '120' },
  },
});

if (!values.accounts) {
  console.error('--accounts <yaml> required');
  process.exit(2);
}

const WAVE_SIZE = Number(values['wave-size']);
const WAVE_INTERVAL_S = Number(values['wave-interval']);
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
  if (!existsSync(dir)) return [];
  return readdirSync(dir).filter(f => f.endsWith('.mpx')).map(f => join(dir, f));
}

function pickClip(dir, excludeRecent) {
  const clips = listClips(dir).filter(c => !excludeRecent.has(c));
  if (clips.length === 0) return listClips(dir)[0] || null;
  return clips[Math.floor(Math.random() * clips.length)];
}

async function readRecentSessions() {
  const f = join(RESULTS, 'sessions.jsonl');
  if (!existsSync(f)) return [];
  const txt = await readFile(f, 'utf8');
  return txt.split('\n').filter(Boolean).map(l => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
}

async function runAttempt(account, recentClips) {
  const clip = pickClip(account.clip_dir, recentClips);
  if (!clip) {
    return { account_id: account.id, error: 'no_clip' };
  }
  const port = await freePort();
  const sessionId = `${account.id}-${Date.now()}`;
  const profile = `/tmp/profile-${account.id}`;

  const env = { ...process.env, CHROME_FAKE_VIDEO_SRC: clip };
  if (account.audio) env.CHROME_FAKE_AUDIO_SRC = account.audio;

  console.log(`[batch] ${account.id} clip=${clip.split('/').pop()}`);

  const chromeArgs = [
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--no-default-browser-check',
  ];
  if (account.proxy) chromeArgs.push(`--proxy-server=${account.proxy}`);
  chromeArgs.push(account.target);

  const chrome = spawn(CHROMIUM_BIN, chromeArgs, { env, stdio: 'ignore' });
  await sleep(2500);

  const watcher = spawn('node', [
    WATCHER, '--port', String(port),
    '--session-id', sessionId,
    '--timeout', String(TIMEOUT_S),
  ], { stdio: 'inherit' });

  await new Promise(r => watcher.once('exit', r));

  chrome.kill('SIGTERM');
  await sleep(500);

  const sessions = await readRecentSessions();
  const row = sessions.reverse().find(r => r.id === sessionId);
  return { account_id: account.id, clip, ...(row || { verdict: null }) };
}

async function main() {
  await mkdir(RESULTS, { recursive: true });
  const accountsTxt = await readFile(values.accounts, 'utf8');
  const cfg = yaml.parse(accountsTxt);
  const accounts = cfg.accounts || [];
  if (accounts.length === 0) {
    console.error('[batch] no accounts in', values.accounts);
    process.exit(2);
  }

  const results = [];
  const recentClips = new Set();
  for (let i = 0; i < accounts.length; i += WAVE_SIZE) {
    const wave = accounts.slice(i, i + WAVE_SIZE);
    console.log(`[batch] wave ${Math.floor(i / WAVE_SIZE) + 1} — ${wave.length} accounts`);
    const settled = await Promise.all(wave.map(a => runAttempt(a, recentClips)));
    for (const r of settled) {
      if (r.clip) recentClips.add(r.clip);
      results.push(r);
    }
    if (i + WAVE_SIZE < accounts.length) {
      console.log(`[batch] sleep ${WAVE_INTERVAL_S}s before next wave`);
      await sleep(WAVE_INTERVAL_S * 1000);
    }
  }

  const verdictCounts = {};
  const reasonCounts = {};
  let pass = 0;
  for (const r of results) {
    const v = r.verdict || 'NO_VERDICT';
    verdictCounts[v] = (verdictCounts[v] || 0) + 1;
    if (r.reason_code) reasonCounts[r.reason_code] = (reasonCounts[r.reason_code] || 0) + 1;
    if (/^(PASSED|OK|SUCCESS|APPROVED)$/i.test(v)) pass++;
  }
  const rate = pass / Math.max(1, results.length);

  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const report = {
    ts: new Date().toISOString(),
    count: results.length,
    passed: pass,
    success_rate: rate,
    verdict_counts: verdictCounts,
    reason_counts: reasonCounts,
    results,
  };
  const outPath = join(RESULTS, `secondary_target_batch_${stamp}.json`);
  await writeFile(outPath, JSON.stringify(report, null, 2));

  console.log('');
  console.log(`=== secondary target batch complete ===`);
  console.log(`accounts: ${results.length}`);
  console.log(`passed:   ${pass}`);
  console.log(`rate:     ${(rate * 100).toFixed(1)}%`);
  console.log(`verdicts: ${JSON.stringify(verdictCounts)}`);
  console.log(`reasons:  ${JSON.stringify(reasonCounts)}`);
  console.log(`report:   ${outPath}`);

  if (rate >= 0.6) console.log('→ PHASE 5 decision: PASS, prepare scaling doc');
  else console.log('→ PHASE 5 decision: iterate, write triage doc');
}

main().catch(e => { console.error(e); process.exit(1); });
