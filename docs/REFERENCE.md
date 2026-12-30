# NLVC v1 language reference

This document is the contract for models and humans. JSON only; no comments, duplicate keys, NaN or infinity. Unknown project/profile keys are rejected to catch model hallucinations. All times are finite decimal **seconds** (not timecode strings). The renderer never modifies source files. Both video and audio output streams are always present, even for a silent or audio-only project.

## Profile (required for all editing commands)

Example:

```json
{
  "version": 1,
  "video": {
    "width": 1280, "height": 720, "fps": "30000/1001",
    "codec": "mpeg4", "pixel_format": "yuv420p", "bitrate": "2500k", "gop": 30
  },
  "audio": {
    "codec": "aac", "sample_rate": 48000, "channels": 2, "bitrate": "128k"
  },
  "container": "mp4", "threads": 1, "filter_threads": 1,
  "background": "black", "master_gain_db": -3
}
```

| Field | Meaning |
|---|---|
| version | Integer 1, required |
| video.width, height | Required even integers (2–16384); source is fit into this canvas |
| video.fps | Required positive number or rational string, at most 240; e.g. "24000/1001" |
| video.codec | Required FFmpeg encoder name (not decoder name) |
| video.pixel_format | Required e.g. yuv420p or yuv444p; encoder must support it |
| video.bitrate | Optional target bit rate string with no units or k/M suffix |
| video.crf | Optional 0–63; encoder-specific; usually omit bitrate if using CRF |
| video.preset | Optional encoder preset string, e.g. ultrafast |
| video.gop | Optional positive integer, keyframe interval in frames |
| audio.codec | Required FFmpeg audio encoder name |
| audio.sample_rate | Required 8000–192000 Hz integer |
| audio.channels | Required 1 (mono) or 2 (stereo); source down/upmixed |
| audio.bitrate | Optional string e.g. "128k"; omit for PCM |
| container | Required FFmpeg muxer name (mp4, matroska, etc.) |
| threads | Decoder/encoder thread count, default 1, 0 = FFmpeg auto |
| filter_threads | Complex filtergraph threads, default 1, 0 = auto |
| background | Named FFmpeg color or 0xRRGGBB, default black |
| master_gain_db | Final mixed audio gain in dB, default 0, range -120..60 |

Codec-specific options and pixel/channel formats are not universally supported. `doctor` lists available names; validation checks selected encoders and filter presence, not every filter option or muxer/codec compatibility. Rendering a preview or very short sample is the definitive check. Profile options are passed as FFmpeg argv, not evaluated as shell code.

## Project

Top-level keys: `version` (integer 1), `assets` (required object), `duration` (optional positive seconds), `video_tracks` (optional array), `audio_tracks` (optional array). Omit duration to infer it from the last clip; empty projects require an explicit duration. The full output is rounded up to an output-frame boundary. Explicit duration may not cut off any clip.

### Assets

An object keyed by unique string IDs (use short names such as camera1). Each entry has:

- `path` required, local file path. Relative to the project JSON directory or supplied `--asset-root`. Absolute paths also work (less portable).
- `kind` optional "media" (default) or "image" for a still PNG/JPEG/etc. Still images loop for the requested length and may carry alpha. Image clips have no source audio; `in` must be 0 and `speed` must be 1.
- Optional `description` (free text) and `moments` (annotations, ignored by renderer). Catalog JSON has a reusable assets object; copy that object into the project, not the entire catalog.

Read only files supplied or authorized by the user. Asset paths are passed as individual arguments, not interpolated into filters.

### Tracks and clips

Each track contains `clips` (array) and optional `name`. Audio tracks also support constant `gain_db`. Order matters for video: tracks listed later are on top; clips within a track listed later are also on top during an overlap. There is no automatic ripple, magnetic snapping, or implicit transition. Audio mixes all active clips, including overlapping clips on the same track.

Both video and audio clips accept:
- `asset`: required ID from assets.
- `at`: required timeline start, >=0.
- `in`: source start, >=0, default 0.
- `duration`: required positive **output** duration.
- `speed`: playback multiplier, default 1, between 0.125 and 8. Consumes `duration * speed` source seconds. E.g. speed 0.5 for four output seconds consumes two source seconds. Audio uses atempo stages to preserve pitch approximately.
- `stream`: zero-based index among streams **of the selected type**, default 0 (not FFprobe's absolute stream index).
- `fade_in`, `fade_out`: lengths in output seconds, default 0; their sum cannot exceed duration. Video fades use alpha, so an overlapping lower clip will be revealed. For a crossfade, overlap the outgoing clip and incoming clip, place incoming above outgoing, and give incoming fade_in equal to overlap. Do not fade out outgoing simultaneously unless intentionally blending to the background.
- `filters`: optional ordered array of trusted FFmpeg filter strings for expert use. See below.

Video starts and ends snap to nearest output frame (half up); timing is half-open [start,end). Audio starts/ends snap to samples. The audio delay is implemented with sample-counted silent prefix, avoiding millisecond rounding. Audio gain curves are evaluated on audio frames, not every individual sample. The renderer seeks at `in` with FFmpeg accurate-seek transcode behaviour, retimes, establishes a clip-local zero clock, converts to project frame rate, and overlays at the snapped timeline time. FFprobe checks known durations with tolerance for container metadata/rounding. Variable frame rate, nonzero stream start offsets, edit lists, inaccurate duration metadata and very short clips can still produce boundary differences. NLVC resets selected stream clocks independently; for sources with intentional A/V stream offsets, compensate on the timeline. Missing source frames expose underlying layers/background; short audio ends with silence. Verify cuts and sync with renders, particularly retimed sources.

### Animation

Parameters documented as animatable accept either a number or:

```json
{"keys": [[0, 0.2], [1.5, 0.8], [3, 0.4]], "interpolation": "smooth"}
```

Times are clip-relative **output** seconds (0 through declared clip duration, not source time); strictly increasing, 1–128 keyframes per parameter. Values clamp to first/last outside keys. Interpolation: `linear` (default), `hold` (step), `smooth` (cubic smoothstep, zero tangent at each key). Animatable parameters: position x/y, uniform scale, rotation, crop x/y, opacity and audio gain. Avoid creating excessively large expressions (OS argv limits).

### Video-only options

- `transform`: optional object. Position `x` and `y` are normalized output coordinates of the **center** of the transformed clip, default (0.5,0.5), range -8..8 (off-screen positions allowed). `scale` (uniform, range 0.01..8) is relative to an aspect-preserving contain-fit in the project canvas, default 1. `rotation` is degrees clockwise, default 0, interpolated numerically (not shortest-arc). These may be animated. Rotation uses an expanded transparent square before scale to prevent cropping; final output is clipped to canvas.
- `crop`: optional object with required static integer `width`, `height` (input pixel units), optional animatable `x`, `y` (top-left source pixel coordinates, default 0). Choose dimensions that fit source, and coordinates within its bounds (FFmpeg may clamp invalid requests). Crop is evaluated before contain-fit and transform. For an animated zoom, use scale or precompute a crop/scale filter. Crop dimensions themselves are not keyframed.
- `opacity`: constant or animated fraction 0..1, default 1. Uses geq alpha multiplication; slower than ordinary transforms. Preserve the incoming alpha (e.g., an image). Alpha fades multiply it.
- `matrix`: optional static affine matrix as six numbers `[a,b,tx,c,d,ty]`, mapping input point (x,y) to (a*x+b*y+tx, c*x+d*y+ty), in **project pixels**. Mutually exclusive with a nonempty transform object. The input is contain-fitted and centered in a transparent project-size canvas first; coordinates are top-left origin. The compiler inverse-maps the matrix with FFmpeg geq, blanking outside pixels. This permits shear, nonuniform scaling and reflections, not projective homographies. Matrix must be nonsingular. It is CPU-expensive; prefer native transform for regular motions. For animation use the keyframed transform fields; arbitrary affine matrix keyframing is not implemented.

For example:

```json
{"asset":"shot","at":3,"in":10,"duration":3,
 "crop":{"width":640,"height":360,"x":{"keys":[[0,0],[3,200]]},"y":100},
 "transform":{"scale":1.1,"x":0.5,"y":0.5,"rotation":{"keys":[[0,0],[3,5]]}}}
```

Source pixel aspect ratios are currently treated as square after contain-fit, and the compositing pipeline is 8-bit YUV 4:4:4 with alpha on clip inputs, then converts to requested output pixel format. This is intended for conventional SDR and square-pixel video, not calibrated HDR or high-bit-depth mastering. Preview profile size changes preserve normalized positions and scales, but pixel-based matrix translations remain literal pixels.

### Audio-only options

- `gain_db`: scalar or animated -120..60 dB, defaults 0; added to static track gain. 6 dB is approximately twice amplitude. It is not normalization. Adjust master gain in profile and track/clip gains to avoid clipping.
- `denoise_db`: 0 (disabled) or 0.01..97 dB spectral noise reduction via afftdn (available in many FFmpeg builds). Start with modest reduction, e.g. 6–10 dB. It does not identify or isolate speech/objects; strong suppression may cause artifacts.
- No audio from a video clip is implicit. Add a corresponding audio clip with same timing/source to retain sound.
- Inputs are mixed additively. All tracks include silence outside active intervals; mixing compensates for FFmpeg's default input-count normalization. There is deliberately no automatic limiter or loudness normalization. Clip/track/master gains should be reviewed and peaks inspected. PCM or lossy encoding can clip excessively loud mixes.

### Expert FFmpeg filters

One unlabelled linear filter per string, e.g.:

```json
{"filters":["eq=brightness=0.03:contrast=1.1","hflip"]}
```

```json
{"filters":["highpass=f=100","lowpass=f=9000","acompressor=threshold=0.125:ratio=3"]}
```

Video filters run after input retiming/trim/crop, before fit and compositing. Audio filters run after retiming/format normalization and denoising, before gain/fades and arrangement. Expert filters may contain FFmpeg expressions but must not supply labels, semicolons, line breaks or extra input/output branches. FFmpeg syntax is passed through, so its escaping rules apply. Do not change timestamps, duration, or stream geometry unexpectedly; advanced multi-input effects can be created as separate FFmpeg preprocessing commands in the user script, then referenced as intermediate assets. The wrapper is not a sandbox: use trusted filters only, and do not use filters that read/write arbitrary files without the user's explicit authorization.

## CLI summary

```text
python3 nlvc.py [--ffmpeg PATH] [--ffprobe PATH] doctor
python3 nlvc.py catalog FILE [FILE ...] --out NEW_DIRECTORY [--asset-root ROOT]
    [--step SECONDS] [--max-frames N] [--start SECONDS] [--end SECONDS]
    [--width PIXELS] [--height PIXELS] [--audio-proxy]
python3 nlvc.py validate PROJECT --profile PROFILE [--asset-root ROOT] [--no-probe]
python3 nlvc.py plan PROJECT --profile PROFILE --output MOVIE [--asset-root ROOT] [--no-probe]
python3 nlvc.py compile PROJECT --profile PROFILE --output MOVIE --script NEW_SCRIPT
    [--asset-root ROOT] [--no-probe]
python3 nlvc.py render PROJECT --profile PROFILE --output MOVIE [--asset-root ROOT]
```

Exit 0 on success, nonzero on failure; validation errors are reported to stderr. `validate` returns JSON duration/frame count/clip counts; `plan` also includes exact argv. `compile` never runs FFmpeg rendering; its script path must not exist. `render` and compiled scripts use FFmpeg `-n` by default; partial output from a failed render may remain and must be removed or renamed by the user. `--no-probe` does not check the local source files, encoders or filters and is for agent planning only.

Recommended short scene workflow for many long inputs:
1. Use preview profile and split the timeline into scenes with local zero origins.
2. Render each scene independently at final profile. Make video/audio formats/codecs identical, avoid encoder incompatibilities.
3. For compatible output streams, make a concat demuxer input list (trusted paths escaped according to FFmpeg rules) and run `ffmpeg -f concat -safe 0 -i scenes.txt -c copy -n final.mkv`. Verify joins and synchronization, especially lossy audio encoder padding. If not compatible, re-encode once from lossless scene renders.

NLVC currently uses a single graph per project. It does not offer real-time previews, automatic segmentation, caching, motion tracking, automatic content recognition, VFR output, arbitrary per-track bus effects or surround audio. These can be added later without replacing FFmpeg.
