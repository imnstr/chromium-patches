# Patch 0002e — PacmanFramePainter → MpxReader overlay

**Status:** Prepared but NOT wired into `apply_patches.py`. Add the anchor
there to enable, then do incremental rebuild.

**Purpose:** When `CHROME_FAKE_VIDEO_SRC=/abs/path/to/clip.mpx` is set, the
FakeVideoCaptureDevice renders frames from the .mpx file instead of the
default pacman animation. .mpx layout: flat concatenation of NV12 frames at
1280x720 (Y plane 1280*720 bytes + UV plane 1280*360 bytes per frame).

## Target file

`media/capture/video/fake_video_capture_device.cc` — `PacmanFramePainter::PaintFrame`
method body, top of function.

## Edit (anchor-based)

Add this entry to `edits_0002_fake_video_device_wiring()` in `apply_patches.py`:

```python
# 0002e: inject MpxReader-based overlay at the top of PaintFrame.
# Only overlays when the frame format matches (NV12 + NV12), otherwise
# falls through to default pacman painting.
edit_string(
    "0002e_painter_overlay",
    cc,  # fake_video_capture_device.cc
    before='void PacmanFramePainter::PaintFrame(base::TimeDelta elapsed_time,\n                                    uint8_t* target_buffer,\n                                    int bytes_per_row) {',
    after='void PacmanFramePainter::PaintFrame(base::TimeDelta elapsed_time,\n                                    uint8_t* target_buffer,\n                                    int bytes_per_row) {\n'
          '  // 0002e: optional overlay from CHROME_FAKE_VIDEO_SRC\n'
          '  {\n'
          '    static base::NoDestructor<std::unique_ptr<media::MpxReader>> g_reader(\n'
          '        media::MpxReader::CreateFromEnv());\n'
          '    if (*g_reader && pixel_format_ == media::PIXEL_FORMAT_NV12) {\n'
          '      static std::atomic<size_t> frame_idx{0};\n'
          '      const auto& reader = **g_reader;\n'
          '      const int w = reader.width();\n'
          '      const int h = reader.height();\n'
          '      const uint8_t* src = reader.FrameAt(\n'
          '          frame_idx.fetch_add(1, std::memory_order_relaxed));\n'
          '      const int copy_w = std::min(w, bytes_per_row);\n'
          '      // Y plane\n'
          '      for (int y = 0; y < h; ++y) {\n'
          '        memcpy(target_buffer + y * bytes_per_row, src + y * w, copy_w);\n'
          '      }\n'
          '      // UV plane (NV12 interleaved)\n'
          '      const uint8_t* uv_src = src + w * h;\n'
          '      uint8_t* uv_dst = target_buffer + h * bytes_per_row;\n'
          '      for (int y = 0; y < h / 2; ++y) {\n'
          '        memcpy(uv_dst + y * bytes_per_row, uv_src + y * w, copy_w);\n'
          '      }\n'
          '      return;\n'
          '    }\n'
          '  }',
    marker='// 0002e: optional overlay from CHROME_FAKE_VIDEO_SRC',
)
```

## Required additional includes in fake_video_capture_device.cc

Adds should go right after existing `#include` block. These are the only
new includes `0002e` needs that aren't already pulled in via existing patches:

```cpp
#include <atomic>
#include <cstring>  // memcpy

#include "base/no_destructor.h"
```

Attach these as a separate edit `0002e_includes` BEFORE `0002e_painter_overlay`:

```python
edit_string(
    "0002e_includes",
    cc,
    before='#include "media/capture/video/c920_capability_baseline.h"\n',
    after='#include "media/capture/video/c920_capability_baseline.h"\n'
          '#include <atomic>\n'
          '#include <cstring>\n'
          '#include "base/no_destructor.h"\n',
    marker='#include "base/no_destructor.h"',
)
```

## Format-mismatch handling

The overlay only activates when:
1. `CHROME_FAKE_VIDEO_SRC` points to a readable NV12 .mpx file
2. `pixel_format_` is `PIXEL_FORMAT_NV12` at runtime

Default `FakeVideoCaptureDevice` uses I420 unless configured otherwise. To
force NV12 output, launch chrome with:
```
--use-fake-device-for-media-stream=file,pixel-format=nv12
```
or set `kFakeVideoCaptureDevicePixelFormat` feature with value `nv12`.

If I420 output is needed, extend MpxReader with an `AsI420` converter that
produces planar Y + U + V from NV12 (the UV plane de-interleaves into two
half-size U and V planes). That is left as 0002f.

## Verification after rebuild

1. Rebuild: `python3 scripts/apply_patches.py && autoninja -C out/Release chrome`
2. Generate NV12 .mpx test clip:
   ```bash
   ffmpeg -i selfie.mp4 -s 1280x720 -pix_fmt nv12 -f rawvideo selfie.mpx
   ```
3. Run smoke: `CHROME_FAKE_VIDEO_SRC=/abs/selfie.mpx node tests/smoke.mjs`
   Expected: new test checks that first frame is NOT uniform gray (i.e.
   overlay actually took effect). Add to smoke.mjs if adopted.
4. Run against local OZ harness, expect `on_complete` with
   `analyses.quality.resolution: PASSED` for a well-framed face clip.
