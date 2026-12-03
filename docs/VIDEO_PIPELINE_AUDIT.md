# Video pipeline audit — end-to-end trace

This document walks every step from the operator's selfie file to the
backend verdict. For each step it notes what has to hold for the next
step to succeed, and the failure mode if it does not.

## 1. Operator prepares the clip

**Input:** any selfie recording (mp4 / mov / webm) — straight-facing,
even lighting, 5–10 s, face centered.

**Transcode to .mpx:**
```bash
ffmpeg -i selfie.mp4 \
       -vf scale=1280:720 \
       -pix_fmt nv12 \
       -f rawvideo \
       -y selfie.mpx
```

**Why these flags:**
- `scale=1280:720`: Chrome's FakeVideoCaptureDevice overlay guard requires
  `bytes_per_row == MpxReader.width()`. `MpxReader` auto-detects
  resolution from file size and tries 1280x720 first, then 640x480. Fixing
  the clip at 1280x720 removes ambiguity.
- `-pix_fmt nv12`: fastest to render. Our overlay handles both NV12 and
  I420; NV12 → NV12 is direct memcpy, NV12 → I420 does UV de-interleave on
  the fly inside the patch.
- `-f rawvideo`: no container, just the Y/UV bytes concatenated frame
  after frame. This is the .mpx format.

**Verify:** file size should be `1280 * 720 * 1.5 * frame_count` bytes
exactly. For a 10-second 30fps clip at 1280x720 NV12 = 300 frames ×
1_382_400 bytes = 414_720_000 bytes (~395 MB).

**Failure modes:**
- Wrong resolution → MpxReader auto-picks a different dim → overlay guard
  trips, no overlay applied, pacman shows → `error_blur`.
- Wrong pixel format (yuv420p instead of nv12) → file size doesn't
  divide evenly for NV12, fails to the RGBA branch at the wrong size, or
  returns nullptr → overlay inactive → pacman shows.

## 2. Operator launches patched chrome

**Command (headful, via Xvfb or directly on DISPLAY=:1):**
```bash
export CHROME_FAKE_VIDEO_SRC=/abs/path/to/selfie.mpx
tests/run_oz.sh                      # or:
/home/alex/chrome-liveness/Release/chrome \
    --user-data-dir=/tmp/oz-profile \
    --no-sandbox \
    --use-fake-ui-for-media-stream \
    --use-fake-device-for-media-stream \
    --enable-features=WebRtcHideLocalIpsWithMdns \
    --disable-features=WebRtcAllowInputVolumeAdjustment,TranslateUI \
    --remote-debugging-port=9222 \
    http://127.0.0.1:8089/
```

**Why each flag:**
- `--use-fake-device-for-media-stream`: activates FakeVideoCaptureDevice
  factory. Without this, patch 0002d's env-var check creates the devices
  config but the factory still is not selected as the capture backend.
  With both the flag AND the env var, we are guaranteed fake device path
  + our overlay activates.
- `--use-fake-ui-for-media-stream`: auto-approves getUserMedia so the
  permission prompt doesn't interrupt headless automation.
- `--enable-features=WebRtcHideLocalIpsWithMdns`: WebRTC host candidates
  (that reveal local IP) are replaced with mDNS names. Important for
  production tenants that log candidate IPs.
- `--disable-features=WebRtcAllowInputVolumeAdjustment`: Chrome won't
  probe the fake audio device for volume adjustment capability — that
  probe can leak that the device is synthetic.
- `--disable-features=TranslateUI`: the translate bar doesn't open.
- `--no-sandbox`: necessary because build host runs as root.

**Patch 0005 note:** these `--use-fake-*` CLI switches are stripped from
the renderer's argv (per patch 0005 guard — active when
CHROME_FAKE_VIDEO_SRC is set). So a page running `JSON.stringify(window.chrome?)`
or any similar probe can not see them.

## 3. Chrome bootstraps FakeVideoCaptureDevice

- Browser process reads env var `CHROME_FAKE_VIDEO_SRC`.
- Patch 0002d: `FakeVideoCaptureDeviceFactory` constructor sees the env
  var and calls `SetToDefaultDevicesConfig(1)` unconditionally, giving
  us exactly one fake video device.
- Patch 0006a: the device's `display_name` becomes `"HD Pro Webcam C920 #0"`.
- Patch 0006b: the device's `device_id` becomes
  `"046d:082d-c920-usb-cam0"`.
- Patch 0003: the device's `getCapabilities()` returns a full C920
  capability table (color_temp, brightness, contrast, saturation, sharpness,
  exposure_compensation, exposure_mode, white_balance_mode, focus_mode).
- Patch 0007: WebGL UNMASKED_VENDOR_WEBGL/UNMASKED_RENDERER_WEBGL return
  Intel/ANGLE strings regardless of the underlying GPU (hides VMware /
  SwiftShader on a VM).

## 4. Page calls navigator.mediaDevices.getUserMedia({video: true})

- `--use-fake-ui-for-media-stream` auto-grants permission.
- Chrome allocates a fake video track. Default resolution is 1280x720
  on current Chrome (requests pass through to the device).
- `track.label` → `"HD Pro Webcam C920 #0"` (patch 0006a) ✅
- `track.getSettings().deviceId` → `"046d:082d-c920-usb-cam0"` (patch 0006b) ✅
- `track.getCapabilities()` → full C920 table (patch 0003) ✅
- Any later `track.applyConstraints({...})` call runs for 8-80ms
  (patch 0001, realistic latency) ✅

## 5. PacmanFramePainter paints each frame (patch 0002e)

Called once per output frame by the FakeVideoCaptureDevice loop.

**Overlay path:**
1. `static NoDestructor<unique_ptr<MpxReader>> g_overlay` is initialised
   on first call; `MpxReader::CreateFromEnv()` opens and reads the .mpx
   file into memory, auto-detects resolution.
2. If MpxReader is valid AND `pixel_format_` is I420 or NV12 AND
   `reader.width() == bytes_per_row` — enter overlay block.
3. Copy Y plane: `h` rows of `copy_w = min(reader.width(), bytes_per_row)`
   bytes each.
4. For NV12 target: copy interleaved UV plane directly, `h/2` rows of
   `copy_w` bytes.
5. For I420 target: de-interleave UV into separate U and V planes
   (`h/2` rows of `copy_w/2` bytes each), placed sequentially after Y.
6. `return;` — skips DrawPacman + DrawGradientSquares.

**Guard conditions that cause fall-through to pacman:**
- `CHROME_FAKE_VIDEO_SRC` unset → `g_overlay` is nullptr.
- .mpx file missing / unreadable → `g_overlay` is nullptr.
- .mpx file size doesn't match any candidate resolution → nullptr.
- Target pixel format is Y16, SK_N32, or anything other than I420/NV12 →
  skip.
- `reader.width() != bytes_per_row` → skip (dimension mismatch).

**Verification in smoke.mjs:**
- P2e samples the live track to a 160x90 canvas, computes greyscale
  variance. Dummy gray .mpx → variance ≈ 0. Real selfie → variance > 50.

## 6. SDK's faceworker (blob-Worker) analyses frames

- SDK reads the track via a captured MediaStream.
- Blob-worker runs face detection (TFJS model from `plugin/vendor/models/`).
- Blur, lighting, pose, size are all computed locally.
- If any check fails → `on_error({code: 'error_blur' | 'error_no_face' |
  ...})`. The video never leaves the browser.
- If local checks pass → SDK streams encoded frames to the backend's
  analyze endpoint (encrypted via AES-CBC over the ECDH-derived key).

**With a real selfie clip:** the faceworker sees a stable face in every
frame, lighting is OK (operator recorded in normal light), pose is
straight → local checks pass → SDK uploads.

## 7. Backend returns `on_complete`

Shape of the payload (reconstructed from the SDK loader source):
```json
{
  "analyses": {
    "quality":  { "resolution": "PASSED" | "FAILED" | ... },
    "liveness": { "resolution": "PASSED" | "FAILED" | ... },
    ...
  }
}
```

A PASSED verdict on `analyses.quality.resolution` means the backend
accepted our video for the liveness check. On the sandbox trynow tenant,
that is the final answer. On production tenants (e.g. BLS Spain), there
may be additional document-matching stages, but the liveness gate is the
one we have been blocked on.

## Failure-mode checklist

| Symptom                              | Likely cause                                  |
|--------------------------------------|-----------------------------------------------|
| `error_virtual_camera`               | Fingerprint patch failed: 0006 or 0007 didn't apply. Check `.apply_patches_report.json`. |
| `error_blur` with dummy gray .mpx    | Expected — the overlay works but there is no face. Use a real selfie. |
| `error_blur` with real selfie .mpx   | Overlay guard tripped. Verify the clip is 1280x720 NV12. Check `strings Release/chrome \| grep 'MpxReader: loaded'` in stderr for the detected dimensions. |
| Smoke P2e variance near 0 with real clip | Overlay inactive. Check env var is set, file is readable, dims match. |
| Smoke P7 fails (VM leak)             | Patch 0007 anchor didn't match. Need to update anchor for current M158 getParameter switch. |
| `on_error` with unfamiliar code      | Grep `docs/SDK_ANALYSIS.md` for the code to find its meaning. |
