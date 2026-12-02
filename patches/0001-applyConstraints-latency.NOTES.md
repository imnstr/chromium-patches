# Patch 0001 — applyConstraints realistic latency

## What

Changes `ApplyConstraintsProcessor::ApplyConstraintsSucceeded`, `ApplyConstraintsFailed`, and `CannotApplyConstraints` in Blink to resolve/reject the JS Promise with realistic UVC driver-reconfiguration latency instead of instantly.

- File: `third_party/blink/renderer/modules/mediastream/apply_constraints_processor.cc`
- Includes added: `<cmath>`, `base/rand_util.h`, `base/time/time.h`
- No header or BUILD.gn changes required.

## Why

Verigram's Dec 2025 paper (arXiv:2512.10653) reaches AUC-ROC > 0.9 against OBS Studio / SplitCam / ManyCam / Iriun using `applyConstraints` request → settle latency as the dominant feature. Real UVC cameras take ms-scale time to reconfigure (sensor stops, reprograms, resumes). Default Chromium resolves the Promise through a zero-delay `PostTask`, producing a perfectly flat near-zero latency distribution — trivially discriminable from a real device.

The latency function samples a Gaussian around 25 ms (σ ≈ 8 ms, clamped to [8, 60] ms), plus a 1 % outlier chance returning 100–300 ms (simulating occasional driver resync). Calibration against a real Logitech C920 would further refine the parameters; the baked values here match the Verigram paper's reported real-device range for its 30 000-session bonafide dataset.

## Verify before applying

- Line numbers in the hunks (@@ -5,8 ... @@, @@ -28,6 ... @@, @@ -322,27 ... @@) are **approximate** for Chromium ~ milestone 158 stable. Apply with `git apply --3way --ignore-whitespace`, or run `git blame third_party/blink/renderer/modules/mediastream/apply_constraints_processor.cc` to re-anchor.
- The entry point `ApplyConstraintsProcessor::ProcessRequest(request, callback)` is stable across the past three years of Chromium. The three settle helpers (`ApplyConstraintsSucceeded`, `ApplyConstraintsFailed`, `CannotApplyConstraints`) have had stable names.
- `base::RandDouble()` is in `base/rand_util.h`. `base::Milliseconds` is in `base/time/time.h`. `std::cos`, `std::log`, `std::sqrt` are in `<cmath>`.

## Signal addressed

- arXiv:2512.10653 features: `response time` on height and FPS tests — now distributed around 25 ms rather than ~0 ms.
- Secondary: masks any micro-signal that OBS Virtual Camera / software-virtualcam paths leak where the virtual device never actually reconfigures.

## Not addressed by this patch

- `applyConstraints` truthfulness (requested vs reported vs actual values). Addressed by patch 0002 which makes the fake device honor width/height/frameRate within declared capabilities and raise `OverconstrainedError` for impossible combinations.
- Capability surface size / completeness. Patch 0003.
