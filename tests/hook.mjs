#!/usr/bin/env node
/**
 * hook.mjs — attach to a running patched chrome via CDP and log everything
 * useful about Oz Try Now interaction.
 *
 * Usage: node tests/hook.mjs <cdp-port>
 *
 * Logs to stdout + /tmp/oz-hook.log:
 *   - every network request URL + method + size + mime
 *   - every response body for JSON / form-like content types
 *   - every console.log / console.error from the page
 *   - every uncaught exception
 *   - WebRTC MediaStream track getSettings/getCapabilities snapshots
 *   - verdict watcher: any response mentioning PASSED/DECLINED/FAILED/decision
 */

import CDP from 'chrome-remote-interface';
import { createWriteStream } from 'node:fs';

const port = parseInt(process.argv[2] || '9222', 10);
const logFile = '/tmp/oz-hook.log';
const log = createWriteStream(logFile, { flags: 'a' });

function stamp() {
  return new Date().toISOString().split('T')[1].slice(0, 12);
}

function write(line) {
  const out = `[${stamp()}] ${line}`;
  console.log(out);
  log.write(out + '\n');
}

function short(s, n = 300) {
  if (!s) return s;
  return s.length > n ? s.slice(0, n) + `…(+${s.length - n})` : s;
}

const VERDICT_PATTERNS = [
  /\bPASSED\b/i, /\bDECLINED\b/i, /\bFAILED\b/i, /\bSUCCESS\b/i,
  /\bverdict\b/i, /\bdecision\b/i, /\bliveness\b/i, /\bresult\b/i,
  /iad/i, /pad/i, /spoof/i,
];

async function main() {
  write(`=== session start, cdp port ${port} ===`);

  const client = await CDP({ port });
  const { Network, Page, Runtime, Target } = client;

  await Network.enable();
  await Page.enable();
  await Runtime.enable();

  // Track request bodies + collect response bodies for interesting mime types.
  const requests = new Map();

  Network.requestWillBeSent(({ requestId, request, type, documentURL }) => {
    requests.set(requestId, { url: request.url, method: request.method, type });
    // Short URL marker so console doesn't drown; long ones saved to log in full.
    const u = request.url.length > 120 ? request.url.slice(0, 120) + '…' : request.url;
    write(`REQ  ${request.method} [${type}] ${u}`);
    if (request.postData && request.postData.length < 2000) {
      write(`     body: ${short(request.postData, 400)}`);
    } else if (request.postData) {
      write(`     body: <${request.postData.length} bytes>`);
    }
  });

  Network.responseReceived(async ({ requestId, response, type }) => {
    const r = requests.get(requestId) || {};
    const ct = response.mimeType || '';
    const status = response.status;
    write(`RES  ${status} [${type}] ${ct}  ${short(response.url, 120)}`);

    // Dump bodies for json / text content types. Skip html/js/css/images.
    const shouldReadBody =
      /json|text\/plain|form|multipart|xml/i.test(ct) ||
      response.url.includes('ozforensics') ||
      response.url.includes('/liveness') ||
      response.url.includes('/analyze') ||
      response.url.includes('/verdict');
    if (!shouldReadBody) return;

    // slight delay so body is ready
    setTimeout(async () => {
      try {
        const { body, base64Encoded } = await Network.getResponseBody({ requestId });
        const raw = base64Encoded ? Buffer.from(body, 'base64').toString('utf8', 0, 4096) : body;
        const brief = short(raw, 800);
        write(`     ↳ body: ${brief}`);
        for (const re of VERDICT_PATTERNS) {
          if (re.test(raw)) {
            write(`     *** VERDICT MATCH on /${re.source}/${re.flags} ***`);
            break;
          }
        }
      } catch (e) {
        // body not available (e.g. redirect / preflight) — ignore silently.
      }
    }, 150);
  });

  Runtime.consoleAPICalled(({ type, args }) => {
    const text = args.map(a => a.value ?? a.description ?? a.unserializableValue ?? '').join(' ');
    write(`JS.${type}: ${short(text, 500)}`);
  });

  Runtime.exceptionThrown(({ exceptionDetails }) => {
    write(`JS.exc:  ${short(JSON.stringify(exceptionDetails), 500)}`);
  });

  // Periodically snapshot active MediaStream tracks so we can see what the page sees.
  setInterval(async () => {
    try {
      const r = await Runtime.evaluate({
        expression: `
          (() => {
            const out = { tracks: [] };
            if (!window.__trackedStreams) return out;
            for (const s of window.__trackedStreams) {
              for (const t of s.getTracks()) {
                out.tracks.push({
                  kind: t.kind, label: t.label, muted: t.muted,
                  settings: t.getSettings ? t.getSettings() : {},
                });
              }
            }
            return out;
          })()
        `,
        returnByValue: true,
      });
      const data = r.result?.value;
      if (data?.tracks?.length) {
        write(`TRACKS: ${JSON.stringify(data.tracks)}`);
      }
    } catch { /* ignore */ }
  }, 5000);

  // Install a lightweight track registry via addScriptToEvaluateOnNewDocument.
  await Page.addScriptToEvaluateOnNewDocument({
    source: `
      window.__trackedStreams = new Set();
      const origGUM = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async (c) => {
        const s = await origGUM(c);
        window.__trackedStreams.add(s);
        console.log('[hook] getUserMedia resolved, tracks=' + s.getTracks().map(t=>t.kind+':'+t.label).join(','));
        return s;
      };
    `,
  });

  write('=== hooks installed, navigating to Oz Try Now ===');
  await Page.navigate({ url: 'https://www.ozforensics.com/trynow' });

  // Keep alive forever until user kills it.
  process.on('SIGINT', () => {
    write('=== session end (SIGINT) ===');
    log.end();
    process.exit(0);
  });
  await new Promise(() => {}); // run forever
}

main().catch(e => {
  console.error('hook error:', e);
  process.exit(1);
});
