# NLVC — Non-Linear Video Compiler

Edit movies as source code. NLVC takes a declarative JSON timeline and an explicitly selected JSON render profile, validates them, and converts them to a CPU-based FFmpeg filtergraph. It can render directly or emit a standalone POSIX shell script. No graphical editor, GPU, Python packages, network access, installation, or AI API is required.

**Designed for agents.** Give an LLM your movie brief, source inventory (with optional descriptions or contact sheets), desired profile, and [AGENTS.md](AGENTS.md). Ask for a shell script you can run offline. The model does not need to generate FFmpeg filtergraph syntax itself.

## Requirements

- Linux, POSIX shell (Bash works), Python 3.6+ standard library, FFmpeg **and** FFprobe.
- A CPU decoder for each input and encoder for your selected profile. No particular GPU, SIMD implementation or external codec library is assumed.
- FFmpeg 4.4+ is the intended baseline; some optional effects or animated filters may require a newer/full build. Check your actual executable via `doctor` and test a short preview. NLVC does not build or install FFmpeg.
- Local seekable media files. Externally linked / streaming sources are not part of the project model.

Run directly from a checkout:

```sh
git clone https://github.com/hdclark/NLVC.git
cd NLVC
python3 nlvc.py --help
python3 nlvc.py doctor > capabilities.json
```

For a self-contained, six-second smoke test (synthetic colours and tones only):

```sh
sh examples/run_demo.sh /tmp/nlvc-demo profiles/preview.json
```

Choose a **new** working directory. The demo creates its source media, JSON project, standalone render script, and movie. It uses FFv1/PCM to make the test inputs, MPEG-4/AAC to encode the preview. No downloads. Run `python3 -m unittest discover -s tests -v` to test the editor.

## Everyday workflow

1. Inventory your files once (see below).
2. Give the agent the resulting inventory, your rough notes, any relevant sheets and a creative brief.
3. Ask for a portable shell script embedding a valid project JSON, with paths relative to your local source directory. Specify the profile file to use.
4. Save and review the script. Run it offline against your local checkout and original media.
5. Render using a preview profile for iterations, then select a final-quality profile.

Commands (outputs are never silently overwritten):

```sh
python3 /path/to/NLVC/nlvc.py validate movie.json --profile /path/to/profile.json
python3 /path/to/NLVC/nlvc.py plan movie.json --profile /path/to/profile.json --output movie.mp4
python3 /path/to/NLVC/nlvc.py render movie.json --profile /path/to/profile.json --output movie.mp4
python3 /path/to/NLVC/nlvc.py compile movie.json --profile /path/to/profile.json \
    --output movie.mp4 --script render.sh
sh render.sh
```

Use `--asset-root /path/to/media` to resolve relative media paths against a chosen directory instead of the project file's directory. Profile and output paths are relative to the current working directory. Every editing command requires `--profile PATH`: profiles can live anywhere, with no installation or registration. `plan` prints JSON including command argv; `compile` writes a shell-quoted command with resolved source/output paths that executes FFmpeg without Python or NLVC on that same machine. `render` calls FFmpeg directly, without a shell. For planning on a machine without the source files or FFmpeg, use `validate/plan/compile --no-probe` (syntax/graph generation only); always validate/render with real assets on the destination machine.

Set `FFMPEG` and `FFPROBE` environment variables (or global `--ffmpeg PATH --ffprobe PATH` options preceding the command) if your binaries have unusual names.

## Source inventory: a low-effort substitute for native video input

```sh
python3 nlvc.py catalog /media/trip/*.mp4 /media/trip/narration.wav \
    --asset-root /media/trip --out trip-index --step 5 --max-frames 48
```

NLVC uses FFprobe to extract streams/durations; it seeks to sampled moments and creates small thumbnails and 4×3 contact sheets. Output directories must be new. Files may have spaces; quote individual paths. The inventory stores paths relative to your selected root, not the absolute source folder.

The output includes:

- `catalog.json`: losslessly reusable asset IDs, relative filenames, durations, stream metadata, and sheet cell-to-source-time mappings.
- `notes.md`: a ready-to-fill description/key-moment template, with sheet time mappings so you can get away with very short notes.
- `assetNNN/sheet_NNN.jpg`: compact grids for an image-capable (but not video-capable) model, or for you to skim visually.
- Individual timestamp-indexed thumbnails for inspection. Add `--audio-proxy` to create optional 16 kHz mono WAV copies for an audio-capable model or local listening.

For a text-only model, paste the catalog and add notes such as:

```text
asset001: helmet camera on a wooded trail. 12.2–15.8 jump; 29–34 fast berm.
asset002: stationary camera facing the rider. 6–9 approach, 9–11 jump,
          11–14 landing. Wind noise. Avoid 0–4 while camera is being set up.
asset003: spoken narration, use 3.5–11.0, remove background hiss.
```

If a promising moment needs a closer look, sample just that file/range in another directory:

```sh
python3 nlvc.py catalog /media/trip/rider.mp4 --asset-root /media/trip \
    --out jump-detail --start 8 --end 12 --step 0.2 --max-frames 30
```

Match refined sheets to their original file paths; catalog IDs depend on input order. The cap spreads samples over the whole selected range (it may increase the requested step). Sheet times are requested seek times, not exact verified frame PTS. Brief events may be missed. NLVC does not automatically recognize objects, speech, scenes, or track motion. Audio proxies and images are optional; you decide what to provide to an external agent. No upload takes place.

## Timeline overview

```json
{
  "version": 1,
  "duration": 12,
  "assets": {
    "camera": {"path": "camera.mp4"},
    "inset": {"path": "other.mp4"},
    "title": {"path": "title.png", "kind": "image"}
  },
  "video_tracks": [
    {"name": "Main", "clips": [
      {"asset": "camera", "in": 16, "at": 0, "duration": 12}
    ]},
    {"name": "Inset", "clips": [
      {"asset": "inset", "at": 2, "in": 5, "duration": 4, "speed": 0.5,
       "transform": {
         "scale": 0.35, "x": {"keys": [[0, 0.2], [4, 0.8]], "interpolation": "smooth"}, "y": 0.7
       }, "fade_in": 0.5, "fade_out": 0.5}
    ]},
    {"name": "Titles", "clips": [
      {"asset": "title", "at": 0, "duration": 2, "fade_out": 0.5}
    ]}
  ],
  "audio_tracks": [
    {"name": "Location audio", "clips": [
      {"asset": "camera", "in": 16, "at": 0, "duration": 12, "denoise_db": 8, "gain_db": -3}
    ]}
  ]
}
```

Video tracks are composited bottom to top; audio tracks are summed. Each clip explicitly specifies its position on the timeline and its input interval. Gaps are black (or profile background) and silent. Source audio plays only if the corresponding audio clip is explicitly placed. Keyframing, static affine matrices, cropping, fades, retiming, gain, noise reduction, alpha layering and trusted per-clip FFmpeg filters are supported.

[Complete project and profile reference](docs/REFERENCE.md) · [Agent instructions and script contract](AGENTS.md) · [Executable synthetic demo](examples/run_demo.sh)

## Profiles

| File | Purpose |
|---|---|
| `profiles/preview.json` | 480×270, 15 fps, native MPEG-4/AAC |
| `profiles/portable.json` | 1280×720, 30 fps, native MPEG-4/AAC |
| `profiles/h264.json` | 1920×1080, 30000/1001 fps, libx264/AAC (optional encoder) |
| `profiles/lossless.json` | 1280×720, 30000/1001 fps, FFv1/PCM in Matroska |

Copy and customize a profile for your machine. Set the matching output extension yourself. The profile controls output dimensions/rate, encoding, pixel format, bitrate or CRF, GOP, preset, container, audio sample rate/channels/codec/bitrate, background, gain and thread limits. No implicit resolution or encoder fallback: an unavailable filter or encoder is a clear error, not a silently changed movie.

## Scope and performance

NLVC is a thin timeline compiler, not a DAW or real-time GUI. Rendering requires decoding, filtering and re-encoding; neither GPU acceleration nor bitstream copying is used. Each clip currently opens its own input instance (allowing separate seeks), and one FFmpeg graph composites the full timeline. Long/complex projects may hit OS argument/file-descriptor limits or CPU/memory limits: render short scenes independently with an identical profile, then concatenate compatible outputs with FFmpeg's concat demuxer. Lossless intermediates avoid repeated lossy encoding. Position/scale/rotation use native filters; arbitrary affine matrices and animated opacity use slower per-pixel FFmpeg expressions. See the reference for precision and compatibility caveats.

No API keys, cloud tools, pip, package manager, Python GUI frameworks or custom video-processing dependencies are needed. Project JSON and generated scripts are ordinary files. **Review scripts, profiles, media, and expert filter strings before running them:** FFmpeg is not a security sandbox and trusted custom filters may access or write local files. Avoid running the editor as root. Never use untrusted playlists or nested media references. All files stay local unless you choose to share them.
