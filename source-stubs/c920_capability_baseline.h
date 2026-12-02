// c920_capability_baseline.h — Logitech HD Pro Webcam C920 capability values.
//
// These values are what Media Foundation / V4L2 return for a stock C920
// `GetCapabilities()` / `MediaStreamTrack.getCapabilities()` query. Sourced
// from UVC descriptor dumps + cross-referenced against WebRTC bug reports.
//
// Used by patch 0003 to replace empty `Range::New()` entries in
// `FakePhotoDevice::GetPhotoState` with realistic C920-shaped values, so
// liveness detectors doing a capability-surface inventory see a device
// indistinguishable from a real UVC webcam.

#ifndef MEDIA_CAPTURE_VIDEO_C920_CAPABILITY_BASELINE_H_
#define MEDIA_CAPTURE_VIDEO_C920_CAPABILITY_BASELINE_H_

namespace media {
namespace c920 {

// Color temperature (Kelvin) — standard C920 UVC advertised range.
constexpr double kColorTempMin = 2800.0;
constexpr double kColorTempMax = 6500.0;
constexpr double kColorTempStep = 10.0;
constexpr double kColorTempDefault = 4000.0;

// Brightness — signed per UVC 1.5 for C920.
constexpr double kBrightnessMin = -64.0;
constexpr double kBrightnessMax = 64.0;
constexpr double kBrightnessStep = 1.0;
constexpr double kBrightnessDefault = 0.0;

// Contrast — unsigned, 0..95 on C920.
constexpr double kContrastMin = 0.0;
constexpr double kContrastMax = 95.0;
constexpr double kContrastStep = 1.0;
constexpr double kContrastDefault = 32.0;

// Saturation — unsigned, 0..100 on C920.
constexpr double kSaturationMin = 0.0;
constexpr double kSaturationMax = 100.0;
constexpr double kSaturationStep = 1.0;
constexpr double kSaturationDefault = 70.0;

// Sharpness — 1..7 on C920.
constexpr double kSharpnessMin = 1.0;
constexpr double kSharpnessMax = 7.0;
constexpr double kSharpnessStep = 1.0;
constexpr double kSharpnessDefault = 4.0;

// Exposure compensation — in EV, standard UVC range.
constexpr double kExposureCompMin = -2.0;
constexpr double kExposureCompMax = 2.0;
constexpr double kExposureCompStep = 0.166666;
constexpr double kExposureCompDefault = 0.0;

// Torch — C920 has none. Leave false; do not fabricate a torch UI.
constexpr bool kSupportsTorch = false;

}  // namespace c920
}  // namespace media

#endif  // MEDIA_CAPTURE_VIDEO_C920_CAPABILITY_BASELINE_H_
