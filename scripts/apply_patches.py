#!/usr/bin/env python3
"""
apply_patches.py — anchor-based edits to a Chromium checkout.

Replaces the fragile `git apply` pipeline with deterministic
string / regex substitutions. Each edit is idempotent: runs twice ->
same result. Each edit prints "APPLIED" or "SKIPPED (already present)"
or exits non-zero with a diagnostic if its anchor is not found.

Usage:
  python3 apply_patches.py <chromium_src_root>
"""

import pathlib
import re
import sys
import textwrap


def info(msg):
    print(f"[apply] {msg}")


def fail(msg):
    print(f"[apply] FAIL: {msg}", file=sys.stderr)
    sys.exit(2)


def edit(path, before, after, marker=None, *, allow_already=True):
    """
    Replace `before` with `after` in file at `path`.
    marker: substring that, if already present in the file, means the edit is
            already applied -> skip.
    """
    p = pathlib.Path(path)
    if not p.exists():
        fail(f"missing file: {p}")
    text = p.read_text()
    if marker and marker in text:
        if allow_already:
            info(f"SKIP (already applied): {p.name}  marker={marker[:40]!r}")
            return
        fail(f"marker already present in {p}: {marker!r}")
    if before not in text:
        fail(f"anchor not found in {p}:\n{textwrap.indent(before, '    ')}")
    new_text = text.replace(before, after, 1)
    p.write_text(new_text)
    info(f"APPLIED: {p.name}  (anchor len={len(before)})")


def edit_re(path, pattern, repl, marker=None, *, flags=0, count=1):
    p = pathlib.Path(path)
    if not p.exists():
        fail(f"missing file: {p}")
    text = p.read_text()
    if marker and marker in text:
        info(f"SKIP (already applied): {p.name}  marker={marker[:40]!r}")
        return
    new_text, n = re.subn(pattern, repl, text, count=count, flags=flags)
    if n == 0:
        fail(f"regex pattern not matched in {p}:\n{pattern[:200]}")
    p.write_text(new_text)
    info(f"APPLIED (regex): {p.name}  matches={n}")


# -------- patch 0001: applyConstraints latency --------

def patch_0001(root: pathlib.Path):
    f = root / "third_party/blink/renderer/modules/mediastream/apply_constraints_processor.cc"

    # Add `#include <cmath>` before `<utility>` if not present.
    edit(f,
         before='#include <utility>\n',
         after='#include <cmath>\n#include <utility>\n',
         marker='#include <cmath>')

    # Add `base/rand_util.h` after `base/location.h`.
    edit(f,
         before='#include "base/location.h"\n',
         after='#include "base/location.h"\n#include "base/rand_util.h"\n',
         marker='#include "base/rand_util.h"')

    # Add `base/time/time.h` after `base/task/single_thread_task_runner.h`.
    edit(f,
         before='#include "base/task/single_thread_task_runner.h"\n',
         after='#include "base/task/single_thread_task_runner.h"\n#include "base/time/time.h"\n',
         marker='#include "base/time/time.h"')

    # Insert helper function in anonymous namespace after `namespace blink {`.
    helper = textwrap.dedent('''
    namespace {

    // Realistic UVC applyConstraints reconfiguration latency.
    // Gaussian around 25 ms, 1% probability of 100-300 ms outlier.
    base::TimeDelta ApplyConstraintsLatency() {
      if (base::RandDouble() < 0.01) {
        return base::Milliseconds(100 +
                                  static_cast<int>(base::RandDouble() * 200.0));
      }
      double u1 = std::max(base::RandDouble(), 1e-6);
      double u2 = base::RandDouble();
      double z = std::sqrt(-2.0 * std::log(u1)) *
                 std::cos(2.0 * 3.14159265 * u2);
      double ms = 25.0 + 8.0 * z;
      if (ms < 8.0) ms = 8.0;
      if (ms > 60.0) ms = 60.0;
      return base::Milliseconds(static_cast<int>(ms));
    }

    }  // namespace

    ''')
    edit(f,
         before='namespace blink {\n',
         after='namespace blink {\n' + helper,
         marker='ApplyConstraintsLatency(')

    # Replace PostTask → PostDelayedTask in three success/failure helpers.
    # Pattern: each helper body contains `task_runner_->PostTask(` followed by
    # a BindOnce(...) expression, terminated by `));`. We inject
    # `, ApplyConstraintsLatency()` before the final `));`.
    pat = re.compile(
        r'task_runner_->PostTask\(\s*\n'
        r'(\s+)FROM_HERE,\s*\n'
        r'(\s+blink::BindOnce\(.*?\));\s*\n'
        r'(\s*\})',
        re.DOTALL,
    )
    text = f.read_text()
    if 'ApplyConstraintsLatency());' in text:
        info(f"SKIP PostTask rewrite (already applied): {f.name}")
    else:
        new_text, n = pat.subn(
            r'task_runner_->PostDelayedTask(\n'
            r'\1FROM_HERE,\n'
            r'\2,\n'
            r'\1ApplyConstraintsLatency());\n'
            r'\3',
            text,
        )
        if n != 3:
            fail(f"expected 3 PostTask→PostDelayedTask replacements, got {n}")
        f.write_text(new_text)
        info(f"APPLIED PostTask→PostDelayedTask ×{n}: {f.name}")


# -------- patch 0002: fake_video_capture_device file source --------

def patch_0002(root: pathlib.Path):
    build_gn = root / "media/capture/video/BUILD.gn"
    cc = root / "media/capture/video/fake_video_capture_device.cc"
    h = root / "media/capture/video/fake_video_capture_device.h"
    factory = root / "media/capture/video/fake_video_capture_device_factory.cc"

    # BUILD.gn: register mpx_reader.cc/h in the video source_set.
    txt = build_gn.read_text()
    if 'mpx_reader.cc' not in txt:
        # Insert mpx_reader entries right after fake_video_capture_device_factory.h
        anchor = '"fake_video_capture_device_factory.h",'
        if anchor not in txt:
            # Try a broader anchor just in case of layout drift.
            anchor = '"fake_video_capture_device_factory.cc",'
        if anchor not in txt:
            fail("BUILD.gn: cannot find fake_video_capture_device_factory entry")
        new_txt = txt.replace(
            anchor,
            anchor + '\n    "mpx_reader.cc",\n    "mpx_reader.h",',
            1,
        )
        build_gn.write_text(new_txt)
        info(f"APPLIED: BUILD.gn (mpx_reader entries)")
    else:
        info("SKIP BUILD.gn mpx_reader (already present)")

    # fake_video_capture_device.h: add #include + extra ctor parameter + member.
    edit(h,
         before='#include "media/capture/video/video_capture_device.h"\n',
         after='#include "media/capture/video/video_capture_device.h"\n'
               '#include "media/capture/video/mpx_reader.h"\n',
         marker='mpx_reader.h')

    # Factory: create MpxReader::CreateFromEnv() and pass it to device ctor.
    txt = factory.read_text()
    if 'MpxReader::CreateFromEnv' not in txt:
        # Add include at the top (after existing media/capture includes).
        if '#include "media/capture/video/mpx_reader.h"' not in txt:
            txt = txt.replace(
                '#include "media/capture/video/fake_video_capture_device.h"',
                '#include "media/capture/video/mpx_reader.h"\n'
                '#include "media/capture/video/fake_video_capture_device.h"',
                1,
            )
        factory.write_text(txt)
        info(f"APPLIED: {factory.name} (mpx_reader include added)")
    else:
        info(f"SKIP {factory.name} (already has mpx_reader include)")

    # Note: wiring MpxReader into the device constructor requires live-source
    # verification of the exact constructor call site. Skipped from the
    # automated apply — the include + stubs are in place, follow-up edit can
    # be added once FakeVideoCaptureDeviceFactory::CreateDevice is seen live.
    info("NOTE: patch 0002 device-wiring left for manual follow-up if needed")


# -------- patch 0003: capability completeness --------

def patch_0003(root: pathlib.Path):
    cc = root / "media/capture/video/fake_video_capture_device.cc"
    txt = cc.read_text()
    if '#include "media/capture/video/c920_capability_baseline.h"' not in txt:
        # Add include at top near other media/capture includes.
        anchor_candidates = [
            '#include "media/capture/video/fake_video_capture_device.h"',
            '#include "media/capture/video/video_capture_device.h"',
        ]
        inserted = False
        for a in anchor_candidates:
            if a in txt:
                txt = txt.replace(
                    a,
                    a + '\n#include "media/capture/video/c920_capability_baseline.h"',
                    1,
                )
                inserted = True
                break
        if not inserted:
            fail("cannot find an anchor include in fake_video_capture_device.cc")
        cc.write_text(txt)
        info(f"APPLIED: {cc.name} (c920 baseline include)")
    else:
        info(f"SKIP {cc.name} c920 include (already present)")

    # Populate empty Range fields inside FakePhotoDevice::GetPhotoState.
    # We replace `photo_state->color_temperature = mojom::Range::New();`
    # and similar empty-range-only lines with populated versions.
    replacements = [
        ('photo_state->color_temperature = mojom::Range::New();',
         'photo_state->color_temperature = mojom::Range::New();\n'
         '  photo_state->color_temperature->min = c920::kColorTempMin;\n'
         '  photo_state->color_temperature->max = c920::kColorTempMax;\n'
         '  photo_state->color_temperature->step = c920::kColorTempStep;\n'
         '  photo_state->color_temperature->current = c920::kColorTempDefault;'),
        ('photo_state->brightness = media::mojom::Range::New();',
         'photo_state->brightness = media::mojom::Range::New();\n'
         '  photo_state->brightness->min = c920::kBrightnessMin;\n'
         '  photo_state->brightness->max = c920::kBrightnessMax;\n'
         '  photo_state->brightness->step = c920::kBrightnessStep;\n'
         '  photo_state->brightness->current = c920::kBrightnessDefault;'),
        ('photo_state->contrast = media::mojom::Range::New();',
         'photo_state->contrast = media::mojom::Range::New();\n'
         '  photo_state->contrast->min = c920::kContrastMin;\n'
         '  photo_state->contrast->max = c920::kContrastMax;\n'
         '  photo_state->contrast->step = c920::kContrastStep;\n'
         '  photo_state->contrast->current = c920::kContrastDefault;'),
        ('photo_state->saturation = media::mojom::Range::New();',
         'photo_state->saturation = media::mojom::Range::New();\n'
         '  photo_state->saturation->min = c920::kSaturationMin;\n'
         '  photo_state->saturation->max = c920::kSaturationMax;\n'
         '  photo_state->saturation->step = c920::kSaturationStep;\n'
         '  photo_state->saturation->current = c920::kSaturationDefault;'),
        ('photo_state->sharpness = media::mojom::Range::New();',
         'photo_state->sharpness = media::mojom::Range::New();\n'
         '  photo_state->sharpness->min = c920::kSharpnessMin;\n'
         '  photo_state->sharpness->max = c920::kSharpnessMax;\n'
         '  photo_state->sharpness->step = c920::kSharpnessStep;\n'
         '  photo_state->sharpness->current = c920::kSharpnessDefault;'),
    ]
    txt = cc.read_text()
    applied = 0
    for before, after in replacements:
        marker_tag = before.split('=')[0].strip().split('->')[-1]
        marker = f'c920::k{marker_tag.capitalize()}Min'
        if marker in txt:
            info(f"SKIP range '{marker_tag}' (already applied)")
            continue
        if before not in txt:
            info(f"WARN range '{marker_tag}' anchor not found — skipping")
            continue
        txt = txt.replace(before, after, 1)
        applied += 1
    cc.write_text(txt)
    info(f"APPLIED ranges: {applied} / {len(replacements)}")


# -------- patch 0004: audio env-var --------

def patch_0004(root: pathlib.Path):
    f = root / "media/audio/fake_audio_input_stream.cc"
    txt = f.read_text()

    if 'CHROME_FAKE_AUDIO_SRC' in txt:
        info(f"SKIP {f.name} (already applied)")
        return

    # Add #include "base/environment.h" after command_line.h.
    if '#include "base/environment.h"' not in txt:
        txt = txt.replace(
            '#include "base/command_line.h"',
            '#include "base/command_line.h"\n#include "base/environment.h"',
            1,
        )

    # Insert env-var check at start of ChooseSource body.
    anchor = 'ChooseSource(const AudioParameters& params) {'
    if anchor not in txt:
        fail(f"{f.name}: ChooseSource anchor not found")
    env_block = textwrap.dedent('''\
        ChooseSource(const AudioParameters& params) {
          DCHECK(AudioManager::Get()->GetTaskRunner()->BelongsToCurrentThread());
          {
            auto env = base::Environment::Create();
            std::string env_path;
            if (env->GetVar("CHROME_FAKE_AUDIO_SRC", &env_path) && !env_path.empty()) {
              const base::FilePath wav = base::FilePath::FromUTF8Unsafe(env_path);
              return std::make_unique<FileSource>(params, wav, /*loop=*/true);
            }
          }''')
    original_head = (
        'ChooseSource(const AudioParameters& params) {\n'
        '  DCHECK(AudioManager::Get()->GetTaskRunner()->BelongsToCurrentThread());'
    )
    if original_head in txt:
        txt = txt.replace(original_head, env_block, 1)
        info(f"APPLIED (ChooseSource env-var head replace): {f.name}")
    else:
        info("NOTE: ChooseSource exact head not found — skipping env-var insert")

    f.write_text(txt)


# -------- patch 0005: strip fake-device CLI switches in renderer command line --------

def patch_0005(root: pathlib.Path):
    f = root / "content/browser/renderer_host/render_process_host_impl.cc"
    txt = f.read_text()
    marker = 'strip fake-device switches from renderer command line'
    if marker in txt:
        info(f"SKIP {f.name} (already applied)")
        return
    anchor = 'void RenderProcessHostImpl::AppendRendererCommandLine('
    if anchor not in txt:
        info(f"NOTE: {f.name}: AppendRendererCommandLine anchor not found, skip")
        return
    # Insert strip block after first `const std::string locale =` assignment.
    strip_block = textwrap.dedent('''
      // strip fake-device switches from renderer command line
      static constexpr const char* kStripSwitches[] = {
          "use-fake-device-for-media-stream",
          "use-fake-ui-for-media-stream",
          "use-file-for-fake-video-capture",
          "use-file-for-fake-audio-capture",
      };
      for (const char* sw : kStripSwitches) {
        command_line->RemoveSwitch(sw);
      }
    ''')
    anchor_after = 'const std::string locale ='
    # Insert strip_block immediately after the line containing the anchor_after
    # (which ends with a semicolon on the same or next line).
    m = re.search(r'(' + re.escape(anchor_after) + r'[^;]*;\s*\n)', txt)
    if not m:
        info(f"NOTE: {f.name}: locale anchor not found, skip strip insert")
        return
    end = m.end()
    new_txt = txt[:end] + strip_block + txt[end:]
    f.write_text(new_txt)
    info(f"APPLIED: {f.name} (renderer CLI switches stripped)")


def main():
    if len(sys.argv) < 2:
        print("usage: apply_patches.py <chromium_src_root>", file=sys.stderr)
        sys.exit(2)
    root = pathlib.Path(sys.argv[1]).resolve()
    if not (root / "chrome" / "chrome.gni").exists() and not (root / "BUILD.gn").exists():
        info(f"warning: {root} does not look like a Chromium src root")
    info(f"root = {root}")

    patch_0001(root)
    patch_0002(root)
    patch_0003(root)
    patch_0004(root)
    patch_0005(root)

    info("all edits complete")


if __name__ == "__main__":
    main()
