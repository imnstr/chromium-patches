# Patch 0004 — fake audio pair via env var

## What

Adds `CHROME_FAKE_AUDIO_SRC` activation path to `FakeAudioInputStream::ChooseSource` in `media/audio/fake_audio_input_stream.cc`. When set, points to a WAV file (48 kHz 16-bit mono, looped) that supplies audio frames instead of the default `BeepingSource` / silence.

## Why

When fake video is active (patch 0002), `getUserMedia({audio: true, video: true})` routes the audio side independently. If the audio track is pure silence or a beep, a detector can trivially flag the pair: a real USB webcam with built-in mic always produces non-zero noise floor + ambient variance. Oz's `video_selfie_blank` normally requests video-only, but some BLS deployments may request `{audio:true, video:true}` for compliance recording — and asking for `{audio:true}` is also a cheap probe: cost-free to request, and if the client declines on a "video-only device" claim while also claiming to be a Logitech C920 (which has a mic), that's inconsistent.

## Reference audio file

Preparation guidance for the operator (not part of the patch):
- 48 kHz, 16-bit PCM, mono WAV
- 10–30 seconds length, loops seamlessly
- Content: real microphone noise floor of a quiet indoor room (open mic + hvac/computer-fan hum). Level −40 to −30 dBFS average.
- Avoid: music, voice, pure digital silence, pure tone.
- `ffmpeg -f alsa -i default -ac 1 -ar 48000 -c:a pcm_s16le -t 15 room.wav` or record from any real mic, then trim/normalize.

Activation:
```bash
export CHROME_FAKE_VIDEO_SRC=/abs/clip.mpx
export CHROME_FAKE_AUDIO_SRC=/abs/room.wav
./chrome https://www.ozforensics.com/trynow
```

## Not addressed

- Audio timestamp skew between video capture and audio capture. If a detector cross-correlates lip movement with audio volume, our video (prerecorded person) + audio (unrelated room tone) won't match — but Oz `video_selfie_blank` is explicitly *passive*, no speech challenge.
- Multi-channel mic (C920 has stereo). This patch provides mono. If a detector reads `MediaTrackSettings.channelCount` and expects stereo, add a secondary hunk to force params to 2-channel. First-cut mono should work for Oz passive flow.

## Verify before applying

- `FileSource` constructor signature in `simple_sources.h` currently accepts `(const AudioParameters&, const base::FilePath&, bool loop)`. If the signature has changed, update the `std::make_unique<FileSource>(...)` call. Also confirm `params` from the ChooseSource lambda is in scope at the inserted hunk — it is in the function parameters so should be fine.
