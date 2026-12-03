#!/usr/bin/env python3
"""
apply_patches.py — anchor-based edits to a Chromium checkout.

Replaces fragile `git apply` with deterministic string / regex replacements.

Design rules:
  - Each edit is idempotent: running twice gives the same result.
  - A missing file or missing anchor logs WARN and continues; it does NOT
    crash the whole run. Individual edits can be re-applied after a drift
    fix.
  - Exit code: 0 if the critical edits (the ones that produce the
    media-capture capability surface and the latency behaviour) applied;
    non-zero only if the Blink-side ApplyConstraintsProcessor edit failed.
  - A JSON summary is written to <root>/.apply_patches_report.json listing
    every edit's status: APPLIED | SKIPPED | WARN_NO_ANCHOR |
    WARN_NO_FILE.

Usage:
  python3 apply_patches.py <chromium_src_root>
"""

import json
import pathlib
import re
import sys
import textwrap


REPORT: list[dict] = []
ROOT: pathlib.Path  # set in main()


def info(msg):
    print(f"[apply] {msg}")


def record(edit_id, status, detail=""):
    REPORT.append({"edit": edit_id, "status": status, "detail": detail})
    info(f"{status}: {edit_id} {detail}")


def resolve_file(candidates):
    """
    Try each candidate path relative to ROOT; return the first one that
    exists, or None.
    """
    for c in candidates:
        p = ROOT / c
        if p.exists():
            return p
    return None


def edit_string(edit_id, file_candidates, before, after, marker=None):
    """
    Replace `before` with `after` exactly once. Idempotent if `marker` is set.
    Non-fatal on missing file or missing anchor — records WARN and returns.
    """
    p = resolve_file(file_candidates)
    if p is None:
        record(edit_id, "WARN_NO_FILE", f"candidates={file_candidates}")
        return
    text = p.read_text()
    if marker and marker in text:
        record(edit_id, "SKIPPED", f"marker already present in {p.name}")
        return
    if before not in text:
        record(edit_id, "WARN_NO_ANCHOR",
               f"anchor not found in {p.name}; first 60 chars={before[:60]!r}")
        return
    p.write_text(text.replace(before, after, 1))
    record(edit_id, "APPLIED", f"{p.name}")


def edit_regex(edit_id, file_candidates, pattern, repl, marker=None, flags=0, expected=1):
    p = resolve_file(file_candidates)
    if p is None:
        record(edit_id, "WARN_NO_FILE", f"candidates={file_candidates}")
        return
    text = p.read_text()
    if marker and marker in text:
        record(edit_id, "SKIPPED", f"marker already present in {p.name}")
        return
    new_text, n = re.subn(pattern, repl, text, flags=flags)
    if n == 0:
        record(edit_id, "WARN_NO_ANCHOR", f"regex matched 0 times in {p.name}")
        return
    if n != expected:
        record(edit_id, "WARN",
               f"regex matched {n}× in {p.name}, expected {expected}; applied anyway")
    p.write_text(new_text)
    record(edit_id, "APPLIED", f"{p.name} (matches={n})")


# -------- edits --------

def edits_0001_applyconstraints_latency():
    f = ["third_party/blink/renderer/modules/mediastream/apply_constraints_processor.cc"]

    edit_string("0001a_include_cmath", f,
                '#include <utility>\n',
                '#include <cmath>\n#include <utility>\n',
                marker='#include <cmath>')

    edit_string("0001b_include_rand_util", f,
                '#include "base/location.h"\n',
                '#include "base/location.h"\n#include "base/rand_util.h"\n',
                marker='#include "base/rand_util.h"')

    edit_string("0001c_include_time", f,
                '#include "base/task/single_thread_task_runner.h"\n',
                '#include "base/task/single_thread_task_runner.h"\n#include "base/time/time.h"\n',
                marker='#include "base/time/time.h"')

    helper = textwrap.dedent('''
    namespace {

    // Realistic UVC applyConstraints reconfiguration latency.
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
    edit_string("0001d_helper_namespace", f,
                'namespace blink {\n',
                'namespace blink {\n' + helper,
                marker='ApplyConstraintsLatency(')

    # PostTask → PostDelayedTask in 3 helpers. Pattern is tolerant of
    # layout: looks for the characteristic `task_runner_->PostTask(` call
    # followed by `FROM_HERE,` and a BindOnce(...) tail ending with `));`.
    edit_regex(
        "0001e_posttask_to_delayed",
        f,
        pattern=(
            r'task_runner_->PostTask\(\s*\n'
            r'(?P<ind>[ \t]*)FROM_HERE,\s*\n'
            r'(?P<body>.*?\))\);'
        ),
        repl=(
            r'task_runner_->PostDelayedTask(\n'
            r'\g<ind>FROM_HERE,\n'
            r'\g<body>,\n'
            r'\g<ind>ApplyConstraintsLatency());'
        ),
        marker='ApplyConstraintsLatency());',
        flags=re.DOTALL,
        expected=3,
    )


def edits_0002_fake_video_device_wiring():
    # 0002 originally wired MpxReader into the fake device via a new
    # constructor parameter. That change requires live-source awareness of
    # the current ctor signature; without that it is too brittle.
    #
    # For a first working build we:
    #   (a) register mpx_reader.cc/h in the appropriate BUILD.gn,
    #   (b) add mpx_reader.h include to the device header so downstream
    #       code can reach MpxReader when manually wired later,
    #   (c) add mpx_reader.h include to the factory .cc so the factory
    #       translation unit can construct MpxReader instances.
    # The actual OnNextFrameDue overlay wiring is deliberately deferred
    # until we can verify the live ctor in the running build.

    # BUILD.gn lives at media/capture/BUILD.gn (verified on M158), not at
    # media/capture/video/. Entries in the sources list are prefixed with
    # "video/" and use 4-space indent.
    gn_candidates = [
        "media/capture/BUILD.gn",
        "media/capture/video/BUILD.gn",   # fallback if ever split
    ]
    p = resolve_file(gn_candidates)
    if p is None:
        record("0002a_build_gn", "WARN_NO_FILE",
               f"candidates={gn_candidates}; stubs still copied")
    else:
        txt = p.read_text()
        if '"video/mpx_reader.cc"' in txt or '"mpx_reader.cc"' in txt:
            record("0002a_build_gn", "SKIPPED", "mpx_reader entries already listed")
        else:
            anchors = [
                '    "video/fake_video_capture_device_factory.h",',
                '    "video/fake_video_capture_device_factory.cc",',
                '    "video/fake_video_capture_device.h",',
                '    "video/fake_video_capture_device.cc",',
                # legacy fallbacks (no video/ prefix)
                '"fake_video_capture_device_factory.h",',
                '"fake_video_capture_device.h",',
            ]
            found = None
            for a in anchors:
                if a in txt:
                    found = a
                    break
            if found is None:
                record("0002a_build_gn", "WARN_NO_ANCHOR",
                       "no fake_video_capture_device entry in BUILD.gn")
            else:
                prefix = 'video/' if found.startswith('    "video/') else ''
                indent = '    ' if found.startswith('    ') else ''
                add = (
                    f'\n{indent}"{prefix}mpx_reader.cc",'
                    f'\n{indent}"{prefix}mpx_reader.h",'
                )
                new_txt = txt.replace(found, found + add, 1)
                p.write_text(new_txt)
                record("0002a_build_gn", "APPLIED", f"{p.name}")

    h = ["media/capture/video/fake_video_capture_device.h"]
    edit_string("0002b_device_h_include", h,
                '#include "media/capture/video/video_capture_device.h"\n',
                '#include "media/capture/video/video_capture_device.h"\n'
                '#include "media/capture/video/mpx_reader.h"\n',
                marker='#include "media/capture/video/mpx_reader.h"')

    # Factory .cc includes fake_video_capture_device_factory.h (self-header),
    # not fake_video_capture_device.h. Anchor on the self-header.
    fac = ["media/capture/video/fake_video_capture_device_factory.cc"]
    edit_string("0002c_factory_include", fac,
                '#include "media/capture/video/fake_video_capture_device_factory.h"\n',
                '#include "media/capture/video/fake_video_capture_device_factory.h"\n'
                '#include "media/capture/video/mpx_reader.h"\n'
                '#include "base/environment.h"\n',
                marker='#include "media/capture/video/mpx_reader.h"')

    # 0002d: factory constructor auto-activates fake device when
    # CHROME_FAKE_VIDEO_SRC env var is set — without the CLI switch.
    # SetToDefaultDevicesConfig(1) populates devices_config_ so that
    # GetDevicesInfo() returns a usable device and CreateDevice() succeeds.
    #
    # The constructor body in M158 contains a DCHECK on thread_checker_ and
    # calls to SetToDefaultDevicesConfig / ParseFakeDevicesConfigFromOptionsString
    # depending on CLI. We inject an unconditional env-var check up front so it
    # wins over the no-switch default of an empty config.
    edit_string(
        "0002d_factory_env_activation",
        fac,
        before='FakeVideoCaptureDeviceFactory::FakeVideoCaptureDeviceFactory() {',
        after='FakeVideoCaptureDeviceFactory::FakeVideoCaptureDeviceFactory() {\n'
              '  {\n'
              '    auto env = base::Environment::Create();\n'
              '    auto src = env->GetVar("CHROME_FAKE_VIDEO_SRC");\n'
              '    if (src && !src->empty()) {\n'
              '      SetToDefaultDevicesConfig(1);\n'
              '    }\n'
              '  }',
        marker='"CHROME_FAKE_VIDEO_SRC"',
    )


def edits_0003_capability_completeness():
    cc = ["media/capture/video/fake_video_capture_device.cc"]

    edit_string("0003a_c920_include", cc,
                '#include "media/capture/video/fake_video_capture_device.h"\n',
                '#include "media/capture/video/fake_video_capture_device.h"\n'
                '#include "media/capture/video/c920_capability_baseline.h"\n',
                marker='#include "media/capture/video/c920_capability_baseline.h"')

    # Populate empty Range fields.
    fields = [
        ("color_temperature", "mojom::Range::New();",
         [("min", "kColorTempMin"), ("max", "kColorTempMax"),
          ("step", "kColorTempStep"), ("current", "kColorTempDefault")]),
        ("brightness", "media::mojom::Range::New();",
         [("min", "kBrightnessMin"), ("max", "kBrightnessMax"),
          ("step", "kBrightnessStep"), ("current", "kBrightnessDefault")]),
        ("contrast", "media::mojom::Range::New();",
         [("min", "kContrastMin"), ("max", "kContrastMax"),
          ("step", "kContrastStep"), ("current", "kContrastDefault")]),
        ("saturation", "media::mojom::Range::New();",
         [("min", "kSaturationMin"), ("max", "kSaturationMax"),
          ("step", "kSaturationStep"), ("current", "kSaturationDefault")]),
        ("sharpness", "media::mojom::Range::New();",
         [("min", "kSharpnessMin"), ("max", "kSharpnessMax"),
          ("step", "kSharpnessStep"), ("current", "kSharpnessDefault")]),
    ]
    for field_name, range_init, kv in fields:
        before = f"photo_state->{field_name} = {range_init}"
        marker = f"c920::{kv[0][1]}"
        populated = [f"  photo_state->{field_name}->{k} = c920::{v};"
                     for k, v in kv]
        after = before + "\n" + "\n".join(populated)
        edit_string(f"0003_range_{field_name}", cc,
                    before=before, after=after, marker=marker)


def edits_0004_audio_env_var():
    f = ["media/audio/fake_audio_input_stream.cc"]
    p = resolve_file(f)
    if p is None:
        record("0004_audio", "WARN_NO_FILE", f"candidates={f}")
        return
    txt = p.read_text()
    if 'CHROME_FAKE_AUDIO_SRC' in txt:
        record("0004_audio", "SKIPPED", "env var already wired")
        return

    changed = False
    # Add base/environment.h after base/command_line.h.
    if '#include "base/environment.h"' not in txt:
        anchor = '#include "base/command_line.h"'
        if anchor in txt:
            txt = txt.replace(
                anchor,
                anchor + '\n#include "base/environment.h"',
                1,
            )
            changed = True
        else:
            record("0004_audio_include", "WARN_NO_ANCHOR",
                   "base/command_line.h not found")

    # Actual ChooseSource (M158): no parameter, uses params_ member.
    # Signature: std::unique_ptr<AudioSourceCallback> FakeAudioInputStream::ChooseSource() {
    # First body line: DCHECK(capture_thread_->task_runner()->BelongsToCurrentThread());
    head_old = (
        'FakeAudioInputStream::ChooseSource() {\n'
        '  DCHECK(capture_thread_->task_runner()->BelongsToCurrentThread());'
    )
    head_new = textwrap.dedent('''\
        FakeAudioInputStream::ChooseSource() {
          DCHECK(capture_thread_->task_runner()->BelongsToCurrentThread());
          {
            auto env = base::Environment::Create();
            std::optional<std::string> env_path =
                env->GetVar("CHROME_FAKE_AUDIO_SRC");
            if (env_path && !env_path->empty()) {
              const base::FilePath wav =
                  base::FilePath::FromUTF8Unsafe(*env_path);
              return std::make_unique<FileSource>(params_, wav, /*loop=*/true);
            }
          }''')
    if head_old in txt:
        txt = txt.replace(head_old, head_new, 1)
        changed = True
    else:
        record("0004_audio_head", "WARN_NO_ANCHOR",
               "ChooseSource head differs from expected text")

    if changed:
        p.write_text(txt)
        record("0004_audio", "APPLIED", p.name)


def edits_0005_strip_fake_switches():
    f = ["content/browser/renderer_host/render_process_host_impl.cc"]
    p = resolve_file(f)
    if p is None:
        record("0005_strip", "WARN_NO_FILE", f"candidates={f}")
        return
    txt = p.read_text()
    marker = 'env-var-based synthesized capture pipeline is active'
    if marker in txt:
        record("0005_strip", "SKIPPED", "already applied")
        return
    # Ensure base/environment.h is included (needed for the env-var guard).
    if '#include "base/environment.h"' not in txt:
        include_anchor = '#include "base/command_line.h"'
        if include_anchor in txt:
            txt = txt.replace(
                include_anchor,
                include_anchor + '\n#include "base/environment.h"',
                1,
            )
            p.write_text(txt)
            record("0005_env_include", "APPLIED", p.name)

    # Use the unique comment `// Pass on the browser locale.` inside
    # AppendRendererCommandLine as the anchor — scoping by function name
    # alone is fragile since `const std::string locale =` also appears in
    # SetRunRendererInProcess.
    unique_anchor = '  // Pass on the browser locale.\n'
    if unique_anchor not in txt:
        record("0005_strip", "WARN_NO_ANCHOR",
               "// Pass on the browser locale. comment not found")
        return

    # Conditional strip: only strip the fake-device switches when the operator
    # has enabled the synthesized capture pipeline via env vars. Without that
    # guard this edit would break Chromium's own test infrastructure that
    # legitimately uses --use-fake-device-for-media-stream.
    strip_block = (
        '  // strip fake-device switches from renderer command line\n'
        '  // when the env-var-based synthesized capture pipeline is active.\n'
        '  {\n'
        '    auto strip_env = base::Environment::Create();\n'
        '    auto strip_v = strip_env->GetVar("CHROME_FAKE_VIDEO_SRC");\n'
        '    if (strip_v && !strip_v->empty()) {\n'
        '      static constexpr const char* kStripSwitches[] = {\n'
        '          "use-fake-device-for-media-stream",\n'
        '          "use-fake-ui-for-media-stream",\n'
        '          "use-file-for-fake-video-capture",\n'
        '          "use-file-for-fake-audio-capture",\n'
        '      };\n'
        '      for (const char* sw : kStripSwitches) {\n'
        '        command_line->RemoveSwitch(sw);\n'
        '      }\n'
        '    }\n'
        '  }\n\n'
    )
    # Insert the strip block just before the locale-passing block.
    new_txt = txt.replace(
        unique_anchor,
        strip_block + unique_anchor,
        1,
    )
    p.write_text(new_txt)
    record("0005_strip", "APPLIED", p.name)


# -------- main --------

def main():
    global ROOT
    if len(sys.argv) < 2:
        print("usage: apply_patches.py <chromium_src_root>", file=sys.stderr)
        sys.exit(2)
    ROOT = pathlib.Path(sys.argv[1]).resolve()
    info(f"root = {ROOT}")

    edits_0001_applyconstraints_latency()
    edits_0002_fake_video_device_wiring()
    edits_0003_capability_completeness()
    edits_0004_audio_env_var()
    edits_0005_strip_fake_switches()

    # Write report.
    report_path = ROOT / ".apply_patches_report.json"
    report_path.write_text(json.dumps(REPORT, indent=2))

    # Summary.
    counts: dict[str, int] = {}
    for row in REPORT:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    info(f"summary: {counts}")
    info(f"report: {report_path}")

    # Critical edits: apply_constraints_processor.cc edits in 0001.
    # If those APPLIED (or SKIPPED as already applied) we exit 0 and let
    # ninja take over. Everything else is nice-to-have for compatibility
    # coverage.
    critical = [r for r in REPORT if r["edit"].startswith("0001")]
    bad = [r for r in critical if r["status"] in ("WARN_NO_FILE", "WARN_NO_ANCHOR")]
    if bad:
        info("CRITICAL edits failed: " + ", ".join(r["edit"] for r in bad))
        sys.exit(2)

    info("critical edits passed; proceeding to build")
    sys.exit(0)


if __name__ == "__main__":
    main()
