#!/usr/bin/env bash
# run_oz.sh — launch patched chrome on live VM display (:1), navigate to
# Oz Try Now, and run hook.mjs in parallel so all network/console/verdict
# traffic streams to /tmp/oz-hook.log.
#
# User watches the chrome window inside VirtualBox; this terminal shows
# the running trace.

set -euo pipefail

CHROME_BIN="${CHROME_BIN:-/home/alex/chrome-liveness/Release/chrome}"
MPX_PATH="${CHROME_FAKE_VIDEO_SRC:-/tmp/test.mpx}"
CDP_PORT="${CDP_PORT:-9222}"
PROFILE_DIR="/tmp/oz-profile"

if [[ ! -x "$CHROME_BIN" ]]; then
  echo "ERROR: no chrome at $CHROME_BIN" >&2
  exit 2
fi
if [[ ! -f "$MPX_PATH" ]]; then
  echo "ERROR: no mpx clip at $MPX_PATH" >&2
  exit 2
fi

# Clean profile for a predictable session.
rm -rf "$PROFILE_DIR"

# Use the live VM X display, not Xvfb — user watches directly in VirtualBox.
export DISPLAY=":1"
export CHROME_FAKE_VIDEO_SRC="$MPX_PATH"

echo "[run_oz] chrome   = $CHROME_BIN"
echo "[run_oz] mpx src  = $MPX_PATH"
echo "[run_oz] display  = $DISPLAY"
echo "[run_oz] cdp port = $CDP_PORT"
echo "[run_oz] profile  = $PROFILE_DIR"
echo

# Launch chrome in the background so we return control to the terminal.
# Flags:
#   --use-fake-ui-for-media-stream        auto-approve getUserMedia
#   --use-fake-device-for-media-stream    activate FakeVideoCaptureDevice
#     (patch 0002d also honours CHROME_FAKE_VIDEO_SRC; keep the flag for
#     environments where the env-var path doesn't fire)
#   --enable-features=WebRtcHideLocalIpsWithMdns
#     suppress host candidate IP leaks via RTCPeerConnection (mDNS-only)
#   --disable-features=WebRtcAllowInputVolumeAdjustment
#     prevent audio-driver probes that might look like fingerprinting
#   --disable-gpu-sandbox / --no-sandbox   needed for root-user build host
"$CHROME_BIN" \
  --user-data-dir="$PROFILE_DIR" \
  --no-sandbox \
  --use-fake-ui-for-media-stream \
  --use-fake-device-for-media-stream \
  --enable-features=WebRtcHideLocalIpsWithMdns \
  --disable-features=WebRtcAllowInputVolumeAdjustment,TranslateUI \
  --no-first-run \
  --no-default-browser-check \
  --remote-debugging-port="$CDP_PORT" \
  --window-size=1280,900 \
  about:blank \
  >/tmp/oz-chrome.log 2>&1 &
CHROME_PID=$!
echo "[run_oz] chrome pid=$CHROME_PID, chrome log=/tmp/oz-chrome.log"

# Wait for CDP to come up before launching the hook.
for i in {1..40}; do
  if curl -sf "http://127.0.0.1:${CDP_PORT}/json/version" >/dev/null 2>&1; then
    echo "[run_oz] CDP is up"
    break
  fi
  sleep 0.25
done

echo "[run_oz] starting hook.mjs — press Ctrl+C to stop."
echo "[run_oz] full trace: tail -f /tmp/oz-hook.log"
echo "--- live trace below ---"

cd "$(dirname "$0")/.."
exec node tests/hook.mjs "$CDP_PORT"
