// mpx_reader.cc — reads header-less 1280x720 NV12/RGBA frame dumps (.mpX)
// into memory buffers suitable for FakeVideoCaptureDevice's PacmanFramePainter
// replacement path.
//
// The .mpX format is a flat concatenation of raw frames:
//   NV12 variant: each frame = width*height*1.5 bytes (Y plane then UV plane)
//   RGBA variant: each frame = width*height*4 bytes
//
// Format is auto-detected from file size modulo one-frame size at a probed
// resolution (defaulting to 1280x720).
//
// This file is designed to be dropped into
//   media/capture/video/mpx_reader.{h,cc}
// and referenced from fake_video_capture_device.cc behind the
// CHROME_FAKE_VIDEO_SRC env var (see patch 0002).

#include "media/capture/video/mpx_reader.h"

#include <cstring>
#include <memory>
#include <optional>
#include <string>

#include "base/containers/span.h"
#include "base/environment.h"
#include "base/files/file.h"
#include "base/files/file_path.h"
#include "base/logging.h"

namespace media {

namespace {

constexpr char kEnvVar[] = "CHROME_FAKE_VIDEO_SRC";

// Try these resolutions in order of preference. The first one whose
// NV12-frame-size divides the file size evenly wins. 1280x720 matches a
// patched FakeVideoCaptureDevice default; 640x480 matches the stock
// default; 1920x1080 and 320x240 cover the common range.
struct Resolution { int w; int h; };
constexpr Resolution kCandidateResolutions[] = {
  {1280, 720},
  { 640, 480},
  {1920, 1080},
  { 320, 240},
};

size_t NV12FrameSize(int w, int h) {
  return static_cast<size_t>(w) * h * 3 / 2;
}

size_t RGBAFrameSize(int w, int h) {
  return static_cast<size_t>(w) * h * 4;
}

}  // namespace

// static
std::unique_ptr<MpxReader> MpxReader::CreateFromEnv() {
  auto env = base::Environment::Create();
  std::optional<std::string> path = env->GetVar(kEnvVar);
  if (!path || path->empty()) {
    return nullptr;
  }
  return CreateFromPath(base::FilePath::FromUTF8Unsafe(*path));
}

// static
std::unique_ptr<MpxReader> MpxReader::CreateFromPath(
    const base::FilePath& path) {
  base::File file(path,
                  base::File::FLAG_OPEN | base::File::FLAG_READ);
  if (!file.IsValid()) {
    LOG(ERROR) << "MpxReader: cannot open " << path.value();
    return nullptr;
  }
  const int64_t size = file.GetLength();
  if (size <= 0) {
    LOG(ERROR) << "MpxReader: empty file " << path.value();
    return nullptr;
  }
  int width = 0;
  int height = 0;
  PixelFormat fmt = PixelFormat::kNV12;
  size_t frame_bytes = 0;
  // Try each candidate resolution; the first one that divides evenly wins.
  for (const auto& r : kCandidateResolutions) {
    const size_t nv12 = NV12FrameSize(r.w, r.h);
    const size_t rgba = RGBAFrameSize(r.w, r.h);
    if (nv12 > 0 && static_cast<size_t>(size) % nv12 == 0) {
      width = r.w;
      height = r.h;
      fmt = PixelFormat::kNV12;
      frame_bytes = nv12;
      break;
    }
    if (rgba > 0 && static_cast<size_t>(size) % rgba == 0) {
      width = r.w;
      height = r.h;
      fmt = PixelFormat::kRGBA;
      frame_bytes = rgba;
      break;
    }
  }
  if (frame_bytes == 0) {
    LOG(ERROR) << "MpxReader: file size " << size
               << " does not divide evenly as NV12/RGBA at any candidate "
               << "resolution (tried 1280x720, 640x480, 1920x1080, 320x240)";
    return nullptr;
  }
  const size_t frame_count = static_cast<size_t>(size) / frame_bytes;
  if (frame_count == 0) {
    LOG(ERROR) << "MpxReader: zero frames in " << path.value();
    return nullptr;
  }
  std::vector<uint8_t> buffer(static_cast<size_t>(size));
  std::optional<size_t> bytes_read = file.Read(0, buffer);
  if (!bytes_read || *bytes_read != static_cast<size_t>(size)) {
    LOG(ERROR) << "MpxReader: short read " << path.value();
    return nullptr;
  }
  VLOG(1) << "MpxReader: loaded " << frame_count << " frames of "
          << (fmt == PixelFormat::kNV12 ? "NV12" : "RGBA") << " at "
          << width << "x" << height << " from " << path.value();
  return std::unique_ptr<MpxReader>(
      new MpxReader(width, height, fmt, frame_bytes, frame_count,
                    std::move(buffer)));
}

MpxReader::MpxReader(int width, int height, PixelFormat format,
                     size_t frame_bytes, size_t frame_count,
                     std::vector<uint8_t> buffer)
    : width_(width),
      height_(height),
      format_(format),
      frame_bytes_(frame_bytes),
      frame_count_(frame_count),
      buffer_(std::move(buffer)) {}

MpxReader::~MpxReader() = default;

const uint8_t* MpxReader::FrameAt(size_t index) const {
  return buffer_.data() + (index % frame_count_) * frame_bytes_;
}

}  // namespace media
