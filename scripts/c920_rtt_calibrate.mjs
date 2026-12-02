#!/usr/bin/env node
/**
 * c920_rtt_calibrate.mjs — measure real Logitech C920 applyConstraints RTT
 *
 * Run once against a machine that has a real Logitech C920 (or any UVC
 * webcam) plugged in. Produces a distribution of applyConstraints round-trip
 * latencies for the arXiv 2512.10653 probe values. Use the resulting
 * distribution to tune the Gaussian parameters in patch 0001.
 *
 * Output: logs/c920_rtt/<unix_ms>.json with:
 *   {
 *     "ua": "<User-Agent>",
 *     "device_label": "<MediaDeviceInfo.label>",
 *     "samples": [
 *       {"probe": {"height": 240}, "rtt_ms": 23.4},
 *       ...
 *     ],
 *     "summary": {
 *       "mean_ms": 25.3, "stdev_ms": 7.8,
 *       "p5_ms": 13.1, "p95_ms": 42.4,
 *       "outlier_pct": 1.4
 *     }
 *   }
 *
 * Usage:
 *   node scripts/c920_rtt_calibrate.mjs
 *
 * Operator: real UVC webcam attached. Run in a browser session via remote
 * debugging (same pattern as stage0 probe). Script attaches, opens a blank
 * page, injects the probe, writes results.
 */

import CDP from 'chrome-remote-interface';
import { mkdir, writeFile } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT_DIR = join(HERE, '..', 'results', 'c920_rtt');
const CDP_PORT = Number(process.env.CDP_PORT || 9222);

const HEIGHT_PROBES = [11, 22, 240, 640, 1001, 3001];
const FPS_PROBES = [1, 5, 30, 60, 120, 200];
const REPS = 5;

const PROBE_JS = `
(async () => {
  function ms() { return performance.now(); }
  const stream = await navigator.mediaDevices.getUserMedia({ video: true });
  const [track] = stream.getVideoTracks();
  const label = track.label;
  const caps = track.getCapabilities ? track.getCapabilities() : {};
  const samples = [];
  for (const h of ${JSON.stringify(HEIGHT_PROBES)}) {
    for (let r = 0; r < ${REPS}; r++) {
      const t0 = ms();
      try { await track.applyConstraints({ height: { ideal: h } }); } catch {}
      samples.push({ probe: { height: h }, rtt_ms: ms() - t0 });
    }
  }
  for (const f of ${JSON.stringify(FPS_PROBES)}) {
    for (let r = 0; r < ${REPS}; r++) {
      const t0 = ms();
      try { await track.applyConstraints({ frameRate: { ideal: f } }); } catch {}
      samples.push({ probe: { frameRate: f }, rtt_ms: ms() - t0 });
    }
  }
  track.stop();
  const vals = samples.map(s => s.rtt_ms).sort((a,b) => a-b);
  const mean = vals.reduce((a,b) => a+b, 0) / vals.length;
  const varr = vals.reduce((a,b) => a + (b-mean)**2, 0) / vals.length;
  const stdev = Math.sqrt(varr);
  const p = (q) => vals[Math.min(vals.length-1, Math.floor(q * vals.length))];
  const outlier_pct = 100 * vals.filter(x => x > mean + 3*stdev).length / vals.length;
  return {
    ua: navigator.userAgent,
    device_label: label,
    capabilities: caps,
    samples,
    summary: { mean_ms: mean, stdev_ms: stdev, p5_ms: p(0.05), p95_ms: p(0.95), outlier_pct }
  };
})()
`;

async function listTargets() {
  const res = await fetch(`http://localhost:${CDP_PORT}/json`);
  return res.json();
}

async function main() {
  await mkdir(OUT_DIR, { recursive: true });

  const targets = await listTargets();
  const target = targets.find(t => t.type === 'page');
  if (!target) {
    console.error('[rtt] no page target. Start Chrome with --remote-debugging-port=9222 and open about:blank first.');
    process.exit(1);
  }
  const client = await CDP({ port: CDP_PORT, target: target.webSocketDebuggerUrl });
  const { Runtime } = client;
  await Runtime.enable();

  console.log('[rtt] running probe on:', target.url);
  const result = await Runtime.evaluate({
    expression: PROBE_JS,
    awaitPromise: true,
    returnByValue: true,
  });

  if (result.exceptionDetails) {
    console.error('[rtt] probe exception:', result.exceptionDetails);
    process.exit(1);
  }

  const out = result.result.value;
  const outFile = join(OUT_DIR, `${Date.now()}.json`);
  await writeFile(outFile, JSON.stringify(out, null, 2));

  console.log('[rtt] device:', out.device_label);
  console.log('[rtt] mean:', out.summary.mean_ms.toFixed(2), 'ms  stdev:', out.summary.stdev_ms.toFixed(2), 'ms');
  console.log('[rtt] p5:', out.summary.p5_ms.toFixed(2), '  p95:', out.summary.p95_ms.toFixed(2));
  console.log('[rtt] outlier %:', out.summary.outlier_pct.toFixed(1));
  console.log('[rtt] wrote', outFile);
  console.log('[rtt] feed these values back into patch 0001 (ApplyConstraintsLatency).');

  await client.close();
}

main().catch(e => { console.error(e); process.exit(1); });
