# Patch 0002 — FakeVideoCaptureDevice reads frames from file

## What

Adds file-based frame source to `FakeVideoCaptureDevice`. Frames are read from a header-less NV12/RGBA buffer whose path comes from the `CHROME_FAKE_VIDEO_SRC` environment variable. When the env var is unset, device behaviour is unchanged (procedural pacman rendering, useful for Chromium tests).

## Why

1. Oz / arXiv:2512.10653 class detectors check that the stream pixels look like a real sensor. Pacman-pattern frames are instant-fail. We need to substitute frames from a prerecorded clip at the lowest layer possible.
2. The `--use-fake-device-for-media-stream` CLI switch is documented as a virtual-camera tell — any liveness detector that greps CommandLine or checks startup args will flag it. This patch enables the fake device via env var instead, leaving the CLI switch unused.
3. The `.mpX` format (raw NV12/RGBA frames, no header, no codec) means the stream pipeline has only one encode: the browser's MediaRecorder on upload. This defeats the double-compression DCT signature that catches "re-encoded-from-mp4" paths.

## Files touched

- `media/capture/video/fake_video_capture_device.{h,cc}` — add `MpxReader` member, copy frame into painter buffer after `PaintAndDeliverNextFrame`
- `media/capture/video/fake_video_capture_device_factory.cc` — create `MpxReader::CreateFromEnv()` at device construction
- `media/capture/video/BUILD.gn` — register `mpx_reader.cc` + `mpx_reader.h`

## New files

- `media/capture/video/mpx_reader.cc` (see `source-stubs/mpx_reader.cc`)
- `media/capture/video/mpx_reader.h` (see `source-stubs/mpx_reader.h`)

Both files are standalone utilities depending only on `base::Environment`, `base::File`, `base::FilePath`. No GN additions besides the source_set entry.

## Activation

```bash
export CHROME_FAKE_VIDEO_SRC=/abs/path/to/clip.mpx
./chrome https://www.ozforensics.com/trynow
```

## Format detection

- NV12 variant: file size must be divisible by `width * height * 3 / 2` (default 1280×720 → 1382400 B/frame)
- RGBA variant: file size must be divisible by `width * height * 4` (default 1280×720 → 3686400 B/frame)
- Resolution hardcoded to 1280×720 for the first cut. If more resolutions are needed later, extend `MpxReader::CreateFromPath` to accept a `{width, height}` arg and probe multiple candidates.

## Cadence jitter

Also adds ±3 ms uniform jitter around the nominal frame interval. Real UVC sensors have ms-scale exposure-dependent cadence variation; perfectly regular 33.33 ms ticks are one of the virtual-cam tells.

## Not addressed by this patch

- `applyConstraints` latency — patch 0001
- Capability surface completeness (empty `whiteBalance` / `colorTemperature` / etc.) — patch 0003
- Audio track pairing — patch 0004
- Hiding any other CLI-based activation tells — patch 0005
- Per-frame timing *beyond* cadence jitter (e.g. `captureTime` metadata on `requestVideoFrameCallback`) — deferred to a future patch if testing shows it's a signal

## Verify before applying

- `OnNextFrameDue` and `FrameDeliverer::PaintAndDeliverNextFrame` names should be stable. If not, the hunk at @@ -102,6 +144 @@ in `fake_video_capture_device.cc` needs re-anchoring — grep for `PaintAndDeliverNextFrame`.
- `target_buffer_for_overlay()` and `target_bytes_per_row()` accessors are **assumed to exist** on FrameDeliverer — they may need to be added as a small supplementary hunk if not present. Grep `FrameDeliverer` in `fake_video_capture_device.cc` for existing accessor patterns; the trimmed source we read only covered the first 40 KB of the file.
- If the accessors are absent, add them in the same patch:
  ```cpp
  uint8_t* target_buffer_for_overlay() { return cached_buffer_; }
  int target_bytes_per_row() { return cached_bytes_per_row_; }
  ```
  and cache the pointer/stride when `PaintFrame` is entered. This is a 10-line supplementary hunk — flag during first build if the base compile fails on these calls.
