# Patch 0005 — strip fake-device CLI switches from renderer command line

## What

In `RenderProcessHostImpl::AppendRendererCommandLine` (the point where the browser process builds the command line passed to each renderer child process), remove any fake-device-related switches before the renderer starts. The renderer-visible CLI never contains:

- `--use-fake-device-for-media-stream`
- `--use-fake-ui-for-media-stream`
- `--use-file-for-fake-video-capture`
- `--use-file-for-fake-audio-capture`

## Why

The fake video and audio paths activated by this patch set use env vars (`CHROME_FAKE_VIDEO_SRC`, `CHROME_FAKE_AUDIO_SRC`) read in the **browser process** (patches 0002, 0004). The renderer process does not need these switches to function.

Detectors that sniff the renderer environment — including some JScrambler Code Integrity probes (Oz uses Jscrambler Enterprise per our Stage-0 findings) and anti-automation libraries that read feature flags via side channels — can infer the presence of these switches. Stripping them removes an easy tell even when another part of the toolchain (enterprise policy, launcher wrapper, parent-process inheritance) accidentally sets them.

## Verify before applying

- `AppendRendererCommandLine` has been in `render_process_host_impl.cc` for many Chromium releases. The hunk should apply cleanly even with line-number drift.
- `base::CommandLine::RemoveSwitch(const char*)` existed as of M110. If Chromium is on a very old milestone, check API — the method may need to be `RemoveSwitch(std::string_view)`.
- This patch is intentionally defensive: if the switches are already absent (typical case), `RemoveSwitch` is a no-op. No functional change for a clean activation path.

## Not addressed

- Browser-process-only observables (e.g. `about:version`, `chrome://flags`). Not accessible from the renderer / page JS.
- Feature-flag bit observables that leak through performance timing or renderer-process memory layout. Out of scope for this patch set; unlikely to be reached by the arXiv 2512.10653 class detector.

## Companion

If a build step shows this hunk failing to apply at the expected location, `AppendRendererCommandLine` may have been split into multiple functions in recent Chromium. Run `git grep 'AppendRendererCommandLine' content/browser/` to find the current definition.
