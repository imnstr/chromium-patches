# Patch 0003 — capability completeness (C920 baseline)

## What

`FakePhotoDevice::GetPhotoState` publishes an inventory for `MediaStreamTrack.getCapabilities()`. Upstream Chromium leaves six ranges empty (`Range::New()` with no min/max/step) — a shape no real UVC device exposes. This patch populates them with reference values from a Logitech HD Pro Webcam C920 UVC descriptor dump, kept in a shared header `c920_capability_baseline.h`.

Also populates `supported_white_balance_modes` which upstream leaves at vector default.

## Why

Oz Forensics' Stage-0 observation payload (304 KB on init) almost certainly includes a `getCapabilities()` dump. Any detector that counts non-empty Range fields or compares against a reference distribution of real devices will flag an empty-range answer as a virtual device. Filling with plausible values silences that signal without introducing new inconsistencies.

## Design choices

1. **C920 as reference**, not a made-up profile. C920 is the single most common commodity webcam in developer machines, so its capability shape is widely cached as "normal" by any fingerprint reference dataset.
2. **`supports_torch` kept false.** C920 has no torch. Fabricating one would create a `torch=true` surface that no OS-level camera state agrees with — the OS does not have a torch to query, so a "yes I have torch" answer that no other subsystem can corroborate is itself a tell. Keep this field honest to the C920 profile.
3. **White balance modes set to {MANUAL, CONTINUOUS}** — matches C920 UVC.
4. **No ISO change.** Upstream fixes ISO at 100, which is realistic for a non-DSLR webcam. Leave alone.
5. **No pan/tilt/zoom change.** Upstream gates these behind `config_.control_support`. If a liveness site enables this config somehow we inherit good behaviour; otherwise the absence of PTZ matches a C920 (which has no mechanical PTZ).

## Not addressed

- `getCapabilities()` surfaces that live outside `PhotoState` (e.g. `MediaTrackSettings` constraint-space like `facingMode`, `aspectRatio`). Those are populated in `media_stream_video_track.cc` and `media_stream_video_source.cc`. Default values from upstream already look correct for a C920-shaped device (`facingMode: "user"`, aspectRatio range from supported formats). Monitor at test time — if BrowserScan / CreepJS parity shows a gap, add a 6th patch.
- `MediaStreamTrack.getSettings()` output. This is populated at frame-deliver time from `FakeDeviceState` — current values look correct. Verify at test time.

## Verify before applying

- The `mojom::PhotoState` field list may have gained new fields after milestone 158. The patch does not touch `supported_background_blur_modes`, segmentation, eye gaze, or face framing — upstream defaults remain. If any of those surfaces become fingerprint-relevant, add to a future iteration patch.
- `media/capture/mojom/image_capture_types.h` is the mojom header declaring `Range` and `MeteringMode`. Include path is already in the upstream file.
