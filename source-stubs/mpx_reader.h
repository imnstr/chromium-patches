// mpx_reader.h — see mpx_reader.cc for description.

#ifndef MEDIA_CAPTURE_VIDEO_MPX_READER_H_
#define MEDIA_CAPTURE_VIDEO_MPX_READER_H_

#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>

#include "base/files/file_path.h"

namespace media {

class MpxReader {
 public:
  enum class PixelFormat {
    kNV12,
    kRGBA,
  };

  // Returns nullptr if CHROME_FAKE_VIDEO_SRC is unset or the file cannot be
  // decoded.
  static std::unique_ptr<MpxReader> CreateFromEnv();
  static std::unique_ptr<MpxReader> CreateFromPath(const base::FilePath& path);

  ~MpxReader();

  int width() const { return width_; }
  int height() const { return height_; }
  PixelFormat format() const { return format_; }
  size_t frame_count() const { return frame_count_; }
  size_t frame_bytes() const { return frame_bytes_; }

  // Returns a pointer into the internal buffer, valid for the lifetime of
  // the reader. `index` is taken modulo frame_count() so callers can loop.
  const uint8_t* FrameAt(size_t index) const;

 private:
  MpxReader(int width, int height, PixelFormat format,
            size_t frame_bytes, size_t frame_count,
            std::vector<uint8_t> buffer);

  const int width_;
  const int height_;
  const PixelFormat format_;
  const size_t frame_bytes_;
  const size_t frame_count_;
  std::vector<uint8_t> buffer_;
};

}  // namespace media

#endif  // MEDIA_CAPTURE_VIDEO_MPX_READER_H_
