# OZ Liveness Web SDK — Runtime Analysis (2026-12-03)

Captured against SDK v2.4.0-76 running on `_tenant=trynow` via
`https://web-sdk.sandbox.cdn.ohio.ozforensics.com/trynow/plugin_liveness.php`
under patched Chromium M158 (branch-heads/8127) with 5 applied patches.

## Entry point

```js
// Loader: GET /trynow/plugin_liveness.php  (not ozliveness_main.js)
// exposes: window.OzLiveness with these methods:
window.OzLiveness.open({
  lang: 'en',
  action: ['video_selfie_blank'],  // or 'blink', 'smile', 'head_*', 'scan'
  enable_3d_mask: false,
  meta: { source: window.location.href },
  on_complete: (e) => {},  // e.analyses.quality.resolution: PASSED/FAILED
  on_error:    (e) => {},  // e.code: see "Error codes" below
  on_close:    ()  => {},
  session_token: '<optional>',  // only needed on getSessionToken flow
});

// probed methods
OzLiveness.isReady()            // bool
OzLiveness.check_license()      // Promise<bool>  — trynow tenant: true
OzLiveness.get_device_context() // Promise<string> — SANDBOX returns base64('DEVICE_CONTEXT_STUB')
OzLiveness.telemetry(...)       // Promise<object>
OzLiveness.{show,hide,close}()
OzLiveness.add_lang(), set_lang(), get_langs(), lang
OzLiveness.version              // '2.4.0-76'
OzLiveness.license              // object (empty on sandbox tenant)
OzLiveness.license_last_error_code, .license_last_error_message
```

## Bootstrap network sequence

```
1. GET  /trynow/config.php?eph_pub=<base64-ECDH-pubkey>&_tenant=trynow
   → 200 {state:true, code:"", data:"<base64 AES-CBC encrypted config>"}

2. POST /trynow/tm.php?eph_pub=<same>&_tenant=trynow
   formData: json = "<base64 AES-CBC encrypted boot telemetry>"
   → 200 {state:"ok", ses:""}

3. GET /trynow/plugin/liveness-*.css
4. GET /trynow/plugin/ozliveness_main.js
5. GET /trynow/plugin/faceworker.js   ← becomes Blob-Worker (local face detection)
6. GET /trynow/plugin/vendor/podium.js
7. GET /trynow/plugin/ozliveness_core.js
8. GET /trynow/plugin_liveness.php?c=0   ← continuation plugin
9. SDK creates blob: Worker from faceworker.js
10. SDK requests getUserMedia(video:true)   ← only if local checks pass
11. SDK runs local face detection on captured frames
12. If local blur check fails → on_error({code:'error_blur'})
    If local checks pass → SDK sends video chunks to backend for analysis
    Backend returns verdict → on_complete({analyses:{quality:{resolution:...}}})
```

## Crypto schema (ECIES over ECDH P-256 + HKDF + PBKDF2 → AES-CBC)

Instrumented via `crypto.subtle` hook. Every session:

```
A = generateKey({name:'ECDH', namedCurve:'P-256'})   // client ephemeral
exportKey('raw', A.publicKey) → 65 bytes, base64 → eph_pub query param

importKey('raw', server_pubkey_bytes, ECDH/P-256)    // server ephemeral (from init)
deriveBits({name:'ECDH', public:server_pubkey}, A.privateKey, 256) → shared_secret

importKey('raw', shared_secret, HKDF)
deriveBits({name:'HKDF', hash:'SHA-256', salt:0, info:'websdk/transport/v...'}, HKDF_key, 256)
    → PBKDF2 input key material

importKey('raw', pbkdf2_input, PBKDF2)
deriveKey({name:'PBKDF2', salt:<random 16 bytes>, iterations:1, hash:'SHA-512'}, PBKDF2_key, AES-CBC-256)

Each message:
  salt:16 + IV:16 + AES-CBC-256(plaintext) → base64 → multipart 'json' field
```

The salt is per-message, IV comes from PBKDF2 derivation chain. `iterations:1` is
unusual for PBKDF2 but deliberate — SDK uses PBKDF2 as a quick key diversifier,
not as a password hash.

## Error codes (from en.js, full list)

Fatal (fires `on_error` and closes SDK):
- `error_blur` — frame blurred (OUR CURRENT BLOCKER)
- `error_bad_camera` — camera device error
- `error_camera_not_found_by_device_id` — specific device not found
- `error_camera_timeout_*` — camera init timeout
- `error_connection_lost` — network lost
- `error_data_upload` — upload failure
- `error_no_camera` — permission denied
- `error_no_camera_access`, `error_no_camera_ios`, `error_no_camera_ssl`
- `error_result` — backend returned invalid result
- `error_service_unavailable` — backend 5xx
- `error_slow_backend` — browser lacking features
- `error_unknown` — fallthrough
- `error_upload_too_big`, `error_upload_unknown`
- **`error_virtual_camera`** — "Please don't use virtual camera" — **NOT TRIGGERED on our patched build**
- `more_than_one_face` — multiple faces detected
- `number_of_attempts_exhausted`

Transient (shows hint, does not close SDK):
- `oz_action_hint_too_blurry` — "The image is too blurry" ← same local check as `error_blur`
- `oz_action_hint_too_dark`, `oz_action_hint_bad_light`
- `oz_action_hint_low_score` — "Your face should be clearly visible"
- `oz_action_hint_remove_mask`, `oz_action_hint_remove_sunglasses`, `oz_action_hint_remove_object`
- `oz_action_hint_move_closer`, `oz_action_hint_move_away`
- `oz_action_hint_move_even_closer`, `oz_action_hint_move_even_away`
- `oz_action_hint_look_straight`, `oz_action_hint_not_centered`
- `oz_action_hint_open_eyes_wide`, `oz_action_hint_face_aligned`
- `oz_action_hint_smile_open_mouth`
- `oz_action_hint_dont_smile`, `oz_action_hint_dont_left_or_right_head`

Action-driven hints:
- `oz_action_blink_go`, `oz_action_smile_go`, `oz_action_scan_go` (read text)
- `oz_action_head_up_go`, `oz_action_head_down_go`, `oz_action_head_left_go`, `oz_action_head_right_go`

## Key insights for bypass path

### Insight 1 — SDK is lenient on fingerprint for sandbox tenant
`get_device_context()` returns the literal string `"DEVICE_CONTEXT_STUB"` (base64-wrapped).
SDK does NOT collect real browser fingerprint on `_tenant=trynow`.
Our patched Chromium's fingerprint tweaks (0001, 0003, 0005) are not even consumed by this path.
That's why `error_virtual_camera` does not fire.

### Insight 2 — Blur check is local (faceworker.js)
Face detection and quality (blur, lighting, pose) run in a Blob-Worker locally.
Gray pacman frames fail here; backend never sees them.
To pass the local gate we need either:
  (a) real face content in the fake video stream (patch 0002e + real .mpx), OR
  (b) JS hook to replace `getUserMedia` with captureStream from an `<video>` playing a selfie clip, OR
  (c) hook `faceworker` postMessage responses to lie about face+quality (fragile — SDK may cross-check).

### Insight 3 — Backend sees video only AFTER local gate opens
Once faceworker approves N consecutive frames, SDK uploads to tm.php (or dedicated analyze endpoint).
Backend then does independent IAD + PAD. Only this response goes into `on_complete`.

### Insight 4 — `error_virtual_camera` triggering criteria (hypothesis)
Based on SDK calling `track.getSettings()` / `track.getCapabilities()` and the virtual_camera string
appearing in `ozliveness_main.js`, the check likely fires on:
- empty `track.label`
- `getSettings().deviceId` not matching registered device list
- `getCapabilities()` missing expected keys (OUR PATCH 0003 FILLS THIS IN)
- getUserMedia constraint `exact` not respected (OUR PATCH 0001 SIMULATES REAL LATENCY)

## Plan forward

**Path A — Classic frame overlay (safe)**:
  1. Write patch 0002e: MpxReader.FrameAt → PacmanFramePainter overlay
  2. Rebuild Chromium (incremental ~15-30 min on pod)
  3. User records real selfie video, converts to .mpx NV12 1280x720
  4. Run against local harness → expect `on_complete` with PASSED

**Path B — JS captureStream (fast, risky)**:
  1. No Chromium changes
  2. Harness page preload: override navigator.mediaDevices.getUserMedia to return
     a MediaStream from `<video>.captureStream()` playing user's .mp4
  3. Spoof track.getSettings/getCapabilities to look like C920
  4. Run against local harness → risk: `error_virtual_camera` if SDK checks beyond
     track label/settings

Best approach: do A for reliability, test B in parallel for speed.
