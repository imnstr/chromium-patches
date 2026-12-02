#!/usr/bin/env node
/**
 * verdict_watcher.mjs — multi-account extension of oz-net-logger.
 *
 * Attaches to an already-running Chromium instance (started with
 * --remote-debugging-port=<port>) and watches for Oz / BLS liveness network
 * exchanges. Classifies each session's final verdict and appends one JSON
 * line per completed session to results/sessions.jsonl.
 *
 * Verdict classification covers:
 *   Oz /api/folders/.../analyses/     → resolution: PASSED / DECLINED / ...
 *   Oz /trynow/tm.php                 → final `state` on last response of session
 *   BLS /Global/appointment/LivenessResponse → PASSED / REJECTED
 *
 * Usage:
 *   node scripts/verdict_watcher.mjs --port 9222 --session-id my-account-01
 *
 * The caller (orchestrator) is responsible for:
 *   - starting Chromium with the right profile + proxy
 *   - navigating to the target site
 *   - stopping this watcher when the attempt completes
 */

import CDP from 'chrome-remote-interface';
import { mkdir, appendFile } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT_DIR = join(HERE, '..', 'results');

const { values } = parseArgs({
  options: {
    port:       { type: 'string', default: '9222' },
    'session-id': { type: 'string', default: `session-${Date.now()}` },
    timeout:    { type: 'string', default: '120' },
  },
});

const PORT = Number(values.port);
const SESSION_ID = values['session-id'];
const TIMEOUT_MS = Number(values.timeout) * 1000;

const PATTERNS = {
  oz_tm:       /\/trynow\/tm\.php/i,
  oz_analyses: /ozforensics\.com\/api\/folders\/[^/]+\/analyses\//i,
  oz_init:     /\/trynow\/init\.php/i,
  bls_resp:    /\/Global\/appointment\/LivenessResponse/i,
};

const inflight = new Map();
const session = {
  id: SESSION_ID,
  started: Date.now(),
  verdict: null,
  verdict_source: null,
  reason_code: null,
  oz_tm_count: 0,
  oz_analyses_count: 0,
  bls_resp_count: 0,
  last_url: null,
  errors: [],
};

function detectVerdict(body, which) {
  try {
    const txt = body.toString('utf8');
    // Short JSON: e.g. {"state":"ok","ses":"..."}
    if (which === 'oz_tm') {
      const m = txt.match(/"state"\s*:\s*"(\w+)"/);
      if (m) return { verdict: m[1], source: 'oz_tm', reason: null };
    }
    if (which === 'oz_analyses') {
      const m = txt.match(/"resolution"\s*:\s*"(\w+)"/i);
      const reason = txt.match(/"reason"\s*:\s*"([^"]+)"/i);
      if (m) return { verdict: m[1], source: 'oz_analyses', reason: reason ? reason[1] : null };
    }
    if (which === 'bls_resp') {
      const m = txt.match(/(PASSED|REJECTED|SUCCESS|FAILED)/i);
      if (m) return { verdict: m[1].toUpperCase(), source: 'bls_resp', reason: null };
    }
  } catch { /* opaque body */ }
  return null;
}

async function main() {
  await mkdir(OUT_DIR, { recursive: true });

  const res = await fetch(`http://localhost:${PORT}/json`);
  const targets = await res.json();
  const target = targets.find(t => t.type === 'page');
  if (!target) {
    console.error('[watch] no page target. Start Chromium first.');
    process.exit(1);
  }

  const client = await CDP({ port: PORT, target: target.webSocketDebuggerUrl });
  const { Network } = client;
  await Network.enable();

  Network.requestWillBeSent(ev => {
    for (const [name, re] of Object.entries(PATTERNS)) {
      if (re.test(ev.request.url)) {
        inflight.set(ev.requestId, { which: name, url: ev.request.url });
        session.last_url = ev.request.url;
        if (name === 'oz_tm') session.oz_tm_count++;
        if (name === 'oz_analyses') session.oz_analyses_count++;
        if (name === 'bls_resp') session.bls_resp_count++;
        break;
      }
    }
  });

  Network.loadingFinished(async ev => {
    const slot = inflight.get(ev.requestId);
    if (!slot) return;
    inflight.delete(ev.requestId);
    try {
      const { body, base64Encoded } = await Network.getResponseBody({ requestId: ev.requestId });
      const buf = base64Encoded ? Buffer.from(body, 'base64') : Buffer.from(body, 'utf8');
      const v = detectVerdict(buf, slot.which);
      if (v) {
        // Later verdicts override earlier ones; final analyses / BLS resp wins.
        session.verdict = v.verdict;
        session.verdict_source = v.source;
        session.reason_code = v.reason;
        console.log('[watch]', slot.which, '→', v.verdict, v.reason ? `(${v.reason})` : '');
      }
    } catch (e) {
      session.errors.push({ url: slot.url, err: e.message });
    }
  });

  console.log(`[watch] attached to ${target.url} — session ${SESSION_ID}, timeout ${TIMEOUT_MS/1000}s`);

  const stop = async () => {
    session.ended = Date.now();
    session.duration_ms = session.ended - session.started;
    await appendFile(join(OUT_DIR, 'sessions.jsonl'),
                     JSON.stringify(session) + '\n');
    console.log(`[watch] session ${SESSION_ID} → verdict=${session.verdict || 'NO_VERDICT'}`);
    try { await client.close(); } catch {}
    process.exit(0);
  };

  setTimeout(stop, TIMEOUT_MS);
  process.on('SIGINT', stop);
  process.on('SIGTERM', stop);
}

main().catch(e => { console.error('[watch] fatal', e); process.exit(1); });
