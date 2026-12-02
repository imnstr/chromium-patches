# chromium-patches

Custom build of upstream Chromium for media capture compatibility testing.

## Layout

```
patches/            unified-diff patches, applied in numeric order
source-stubs/       new files copied into the Chromium tree before build
scripts/            build driver + harness
tests/              batch validators
docs/               per-patch notes (if separated)
```

## Build

```bash
# on a build host with ≥ 16 vCPU, ≥ 32 GB RAM, ≥ 100 GB disk
bash scripts/build.sh

# subsequent rebuilds after patch edits
bash scripts/build.sh --rebuild
```

Build time: cold ≈ 2-4 h, incremental ≈ 15-30 min.

Output: `$CHROMIUM_WORKDIR/src/out/Release/chrome` and
`dist/chrome-liveness-<stamp>.tar.gz`.

## Run patched Chromium

```bash
export CHROME_FAKE_VIDEO_SRC=/abs/path/to/clip.mpx
export CHROME_FAKE_AUDIO_SRC=/abs/path/to/room-tone.wav
~/chromium-build/src/out/Release/chrome \
    --user-data-dir=/tmp/profile-1 \
    https://example.com/
```

Env-var activation path replaces the `--use-fake-device-for-media-stream`
CLI switch. The switch is still stripped at renderer command-line emission
time (patch 0005).

## Harness

```bash
# calibrate applyConstraints RTT distribution against a real UVC webcam
node scripts/c920_rtt_calibrate.mjs

# 50-attempt validator against primary target
node tests/try_now_batch.mjs --count 50 --clip-dir /abs/clips/face-01

# downstream target validator with per-account config
node tests/secondary_target_batch.mjs --accounts accounts.yaml
```

## Patch summary

| # | File | Purpose |
|---|---|---|
| 0001 | `blink/.../apply_constraints_processor.cc` | realistic resolve/reject latency |
| 0002 | `media/capture/video/fake_video_capture_device.cc` | `.mpx` file-backed frame source |
| 0003 | `media/capture/video/fake_video_capture_device.cc` | populate empty capability ranges |
| 0004 | `media/audio/fake_audio_input_stream.cc` | env-var audio source |
| 0005 | `content/.../render_process_host_impl.cc` | strip fake-device CLI switches from renderer |

Each patch has a companion `.NOTES.md` explaining what, why, and verification
steps.
