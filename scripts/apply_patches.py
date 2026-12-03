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

    # 0002e: inject MpxReader-based frame overlay at the top of
    # PacmanFramePainter::PaintFrame. Only activates for NV12 target
    # pixel format; otherwise falls through to default pacman painting.
    cc = ["media/capture/video/fake_video_capture_device.cc"]
    edit_string(
        "0002e_painter_includes",
        cc,
        before='#include "media/capture/video/fake_video_capture_device.h"\n',
        after='#include "media/capture/video/fake_video_capture_device.h"\n'
              '#include <atomic>\n'
              '#include <cstring>\n'
              '#include "base/no_destructor.h"\n'
              '#include "media/capture/video/mpx_reader.h"\n',
        marker='media/capture/video/mpx_reader.h',
    )
    # PacmanFramePainter::PaintFrame signature in M158 (verified against live
    # source). IMPORTANT: `bytes_per_row` has default value 0 in the header and
    # most call sites invoke PaintFrame with only 2 args. We therefore derive
    # stride from fake_device_state_->format.frame_size.width() when
    # bytes_per_row is 0. Buffer-arithmetic sites are wrapped in UNSAFE_TODO
    # to match the file's existing style and keep -Wunsafe-buffer-usage happy.
    anchor_before = ('void PacmanFramePainter::PaintFrame('
                     'base::TimeDelta elapsed_time,\n'
                     '                                    uint8_t* target_buffer,\n'
                     '                                    int bytes_per_row) {')
    anchor_after = anchor_before + (
        '\n'
        '  // 0002e overlay: copy frames from CHROME_FAKE_VIDEO_SRC when set.\n'
        '  {\n'
        '    static base::NoDestructor<std::unique_ptr<media::MpxReader>>\n'
        '        g_overlay(media::MpxReader::CreateFromEnv());\n'
        '    if (*g_overlay && (pixel_format_ == Format::NV12 ||\n'
        '                       pixel_format_ == Format::I420)) {\n'
        '      const int target_w =\n'
        '          fake_device_state_->format.frame_size.width();\n'
        '      const int target_h =\n'
        '          fake_device_state_->format.frame_size.height();\n'
        '      const int row_stride = bytes_per_row > 0 ? bytes_per_row : target_w;\n'
        '      const auto& r = **g_overlay;\n'
        '      if (r.width() == target_w && r.height() == target_h) {\n'
        '        static std::atomic<size_t> frame_idx{0};\n'
        '        const uint8_t* src = r.FrameAt(\n'
        '            frame_idx.fetch_add(1, std::memory_order_relaxed));\n'
        '        // Y plane: target_h rows of target_w bytes, stride row_stride.\n'
        '        for (int y = 0; y < target_h; ++y) {\n'
        '          std::memcpy(UNSAFE_TODO(target_buffer + y * row_stride),\n'
        '                      UNSAFE_TODO(src + y * target_w),\n'
        '                      target_w);\n'
        '        }\n'
        '        const uint8_t* uv_src = UNSAFE_TODO(src + target_w * target_h);\n'
        '        if (pixel_format_ == Format::NV12) {\n'
        '          uint8_t* uv_dst =\n'
        '              UNSAFE_TODO(target_buffer + target_h * row_stride);\n'
        '          for (int y = 0; y < target_h / 2; ++y) {\n'
        '            std::memcpy(UNSAFE_TODO(uv_dst + y * row_stride),\n'
        '                        UNSAFE_TODO(uv_src + y * target_w),\n'
        '                        target_w);\n'
        '          }\n'
        '        } else {\n'
        '          // Format::I420: de-interleave UV into separate U and V\n'
        '          // planes of (target_w/2) x (target_h/2), each with stride\n'
        '          // row_stride/2, placed sequentially after the Y plane.\n'
        '          const int uv_w = target_w / 2;\n'
        '          const int uv_row = row_stride / 2;\n'
        '          uint8_t* u_dst =\n'
        '              UNSAFE_TODO(target_buffer + target_h * row_stride);\n'
        '          uint8_t* v_dst =\n'
        '              UNSAFE_TODO(u_dst + (target_h / 2) * uv_row);\n'
        '          for (int y = 0; y < target_h / 2; ++y) {\n'
        '            const uint8_t* row =\n'
        '                UNSAFE_TODO(uv_src + y * target_w);\n'
        '            uint8_t* ur = UNSAFE_TODO(u_dst + y * uv_row);\n'
        '            uint8_t* vr = UNSAFE_TODO(v_dst + y * uv_row);\n'
        '            for (int x = 0; x < uv_w; ++x) {\n'
        '              UNSAFE_TODO(ur[x] = row[2 * x]);\n'
        '              UNSAFE_TODO(vr[x] = row[2 * x + 1]);\n'
        '            }\n'
        '          }\n'
        '        }\n'
        '        return;\n'
        '      }\n'
        '    }\n'
        '  }'
    )
    edit_string(
        "0002e_painter_overlay",
        cc,
        before=anchor_before,
        after=anchor_after,
        marker='// 0002e overlay: copy frames from CHROME_FAKE_VIDEO_SRC',
    )


def edits_0006_device_label():
    """
    Replace "fake_device_%d" / "/dev/video%d" with realistic C920 identifiers
    so navigator.mediaDevices.enumerateDevices()[*].label does not scream
    "I am Chromium's fake device factory".
    """
    fac = ["media/capture/video/fake_video_capture_device_factory.cc"]
    # display_name — the user-visible label. Keep %d so StringPrintf consumes
    # its `entry_index` argument without -Wformat-extra-args; with device-count=1
    # the resulting label is "HD Pro Webcam C920 #0".
    edit_string(
        "0006a_display_name",
        fac,
        before='"fake_device_%d"',
        after='"HD Pro Webcam C920 #%d"',
        marker='HD Pro Webcam C920 #%d',
    )
    # device_id mask — becomes entry.device_id after StringPrintf, which is
    # also what navigator.mediaDevices.enumerateDevices()[*].deviceId returns.
    edit_string(
        "0006b_device_id",
        fac,
        before='"/dev/video%d"',
        after='"046d:082d-c920-usb-cam%d"',
        marker='046d:082d-c920-usb-cam%d',
    )


def edits_0007_webgl_vendor_renderer():
    """
    Patch Blink WebGL's getParameter to return innocuous UNMASKED_VENDOR_WEBGL
    and UNMASKED_RENDERER_WEBGL strings regardless of the actual GPU. On a VM
    these would otherwise read "VMware, Inc." / "SwiftShader" / "ANGLE (VMware,
    SVGA3D; build RELEASE; ...)" — a dead giveaway.

    In M158 the case labels use `WebGLDebugRendererInfo::kUnmasked*Webgl` (the
    extension's enum), NOT `GL_UNMASKED_*_WEBGL`. We anchor on the inner
    return expression `String(ContextGL()->GetString(GL_RENDERER)));` which
    is unique to this file.
    """
    cc = [
        "third_party/blink/renderer/modules/webgl/webgl_rendering_context_base.cc",
    ]
    # edit_regex matches ALL occurrences (re.subn with no count), so even if
    # WebGL1 and WebGL2 share this file and both have the pattern, both get
    # spoofed. `expected` is loosened via a large upper bound in the WARN path.
    # Keep the renderer string consistent with the browser's UA ("X11; Linux
    # x86_64"). D3D11 strings would flag as UA/GPU inconsistency. ANGLE on
    # Linux typically wraps Mesa OpenGL, so mimic that path.
    edit_regex(
        "0007a_unmasked_renderer",
        cc,
        pattern=re.escape('String(ContextGL()->GetString(GL_RENDERER)));'),
        repl='String("ANGLE (Intel, Mesa Intel(R) UHD Graphics 620 (KBL GT2), OpenGL 4.6)"));',
        marker='Mesa Intel(R) UHD Graphics 620 (KBL GT2)',
        expected=1,
    )
    edit_regex(
        "0007b_unmasked_vendor",
        cc,
        pattern=re.escape('String(ContextGL()->GetString(GL_VENDOR)));'),
        repl='String("Google Inc. (Intel)"));',
        marker='Google Inc. (Intel)',
        expected=1,
    )


def edits_0008_hardware_concurrency():
    """
    Cap navigator.hardwareConcurrency to 8 so we never report the 32 vCPUs of
    a build pod or 16 vCPUs of a dev VM. 8 is the modal value for consumer
    laptops / desktops and does not stand out.
    """
    cc = [
        "third_party/blink/renderer/core/frame/navigator_concurrent_hardware.cc",
    ]
    edit_string(
        "0008_hardware_concurrency",
        cc,
        before='unsigned NavigatorConcurrentHardware::hardwareConcurrency() const {',
        after='unsigned NavigatorConcurrentHardware::hardwareConcurrency() const {\n'
              '  // 0008: cap at 8 to mimic common consumer hardware.\n'
              '  const unsigned real = base::SysInfo::NumberOfProcessors();\n'
              '  return std::min<unsigned>(real, 8u);',
        marker='// 0008: cap at 8 to mimic common consumer hardware.',
    )


def edits_0009_ua_brands_normalize():
    """
    Normalize navigator.userAgentData.brands to match Chrome stable on Windows,
    so sites can't fingerprint us as "Chromium 158 on Linux dev build".
    """
    # This is the bootstrap point for brand_version_list — in M158 it lives in
    # components/embedder_support/user_agent_utils.cc.
    cc = ["components/embedder_support/user_agent_utils.cc"]
    # Inject a returning branch right at the top of GetUserAgentBrandList().
    edit_string(
        "0009_ua_brand_list",
        cc,
        before='std::vector<blink::UserAgentBrandVersion> GetUserAgentBrandList(',
        after='std::vector<blink::UserAgentBrandVersion> GetUserAgentBrandList_OVERRIDE_(\n'
              '    const std::string& major_version,\n'
              '    blink::UserAgentBrandVersionType output_version_type,\n'
              '    const UserAgentOptions& options) {\n'
              '  // 0009: hard-code a Chrome-stable-on-Windows brand list.\n'
              '  return {\n'
              '    {"Not=A?Brand",     "99"},\n'
              '    {"Google Chrome",   "158"},\n'
              '    {"Chromium",        "158"},\n'
              '  };\n'
              '}\n'
              'std::vector<blink::UserAgentBrandVersion> GetUserAgentBrandList(',
        marker='0009: hard-code a Chrome-stable-on-Windows brand list',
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
    edits_0006_device_label()
    edits_0007_webgl_vendor_renderer()
    # 0008 (hardwareConcurrency cap) and 0009 (UA-CH brand list) are drafted
    # but their anchors in M158 are uncertain. Enable only after verifying
    # exact signatures against the live source tree.
    # edits_0008_hardware_concurrency()
    # edits_0009_ua_brands_normalize()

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
