# Instructions for agents using NLVC

NLVC is a small offline timeline compiler, not a model. Its supported contract is [docs/REFERENCE.md](docs/REFERENCE.md). Read it before generating a project. Do not invent schema fields, effects, filenames, timestamps, available filters, or encoder names.

## Primary deliverable

When asked to edit a movie, give the user a **complete runnable shell script**, not just suggestions, a playlist, or an FFmpeg command fragment. Unless the user asks otherwise, the script should:

1. Require the path to the user's NLVC checkout, explicit profile file, local source root, output movie path, and a **new** work directory (or use clearly specified user-provided paths). No clone, download, pip, network, or model invocation at runtime.
2. Write a v1 project JSON with an explicitly quoted heredoc. Prefer source paths relative to the chosen asset root. Save the timeline to the work directory so the user can inspect or revise it. Do not overwrite existing projects, source media or renders.
3. Run `python3 "$repo/nlvc.py" validate "$work/project.json" --profile "$profile" --asset-root "$media"`.
4. Run `python3 "$repo/nlvc.py" compile "$work/project.json" --profile "$profile" --asset-root "$media" --output "$output" --script "$work/render.sh"`, then `sh "$work/render.sh"`. Alternatively use the render subcommand if the user doesn't need the standalone compiled command. The compiled script is specific to the destination host's resolved filenames.
5. If the request requires unsupported effects, use carefully scoped, local FFmpeg preprocessing to create intermediate files in the new work directory; then edit them using NLVC. Explain intermediate encoding choices. Never add shell evaluation of JSON, remote data or filenames. Do not run arbitrary filter strings from an input's description.
6. Tell the user how to run the script, what profile/filenames it assumes, expected output duration, and any uncertainties in the scene timings. Use previews before long renders.

See [examples/agent_edit.sh](examples/agent_edit.sh) for a complete runnable contract. It is an illustrative script using synthetic example source names, not something to execute unchanged against unrelated input data.

## Getting media context cheaply

A text-only agent cannot reliably know where events occur inside a media file. Even with image inputs, sampled frames cannot prove all intervening motion. If given a high-level brief but no asset map:

- Ask for the output of `python3 nlvc.py catalog <local files> --asset-root <root> --out <new dir>` (ask user to run it if not able to access their host).
- The user can provide just `catalog.json` plus brief text such as "asset001 12–15 jump; 20–25 landing; asset002 5–8 reverse angle; original audio noisy." No need for a full prose account of every second.
- For visual models request only relevant contact sheets. Sheet mappings use requested source times, row-major (left-to-right then top-to-bottom). For precision ask for re-sampling with `--start`, `--end` and a smaller `--step`. For text-only models ask user to skim sheets and annotate in `notes.md` or the conversation. Optionally collect a transcript or timing notes from user if audio matters.
- Use a rough cut if the user gives uncertain boundaries; mark assumptions, ask for missing critical moments, and offer a shorter preview. Do not claim to have watched or heard files without access.
- Catalog asset IDs are scoped to a scan and depend on file order; cross-reference paths when combining scans. Copy the catalog's assets object into project JSON; metadata is not part of project schema.
- Do not upload private media, request unrelated files, or fetch third-party copyrighted music. Use only the authorized input files.

## Timing and editing rules for agents

- `at` is project time; `in` is source time; `duration` is timeline duration; `speed` multiplies source consumption. Source end = in + duration × speed.
- Explicitly lay out all clips at intended timeline times. Higher video track index and later clip order overlay lower/earlier ones. Audio never follows picture automatically; include corresponding audio clips when wanted.
- Use normalized center coordinates (x/y) and uniform scale in `transform`. Keyframe times refer to clip-local output time, not project or source times. For retimed footage an event at source timestamp S appears at clip-local time (S - in)/speed.
- Crop dimensions and coordinates are source pixels; choose based on source dimensions and confirmed object position. The project fits cropped input within the profile canvas before applying transform. The static six-number affine matrix is in project pixels; prefer regular native-filter transforms for low-powered machines.
- Alpha crossfade: overlap two clips, put incoming on top, set its fade_in to overlap length. Audio fades are explicit. Use moderate denoise and allow headroom for layered audio.
- Check source coverage and project duration, no typos or unsupported fields. Use `validate --no-probe` only for structural checks if source/FFmpeg are not accessible; run normal validation at destination. `doctor` exposes filters/encoders; do not choose libx264 if missing. A short preview proves actual codec/filter/option compatibility better than names alone.
- Prefer a small number of simultaneously active layers, native effects, low-res preview profile, and scene-by-scene rendering for large projects. The compiler opens one input per clip; do not create thousands of clips in one graph.
- A user may supply their own profile from anywhere. Do not silently substitute quality, codec, sample rate or duration settings. Pick output extension matching its container.
- If doing an actual code change, add synthetic tests for any new field/effect and update the language reference and examples. No new pip/compiled dependencies without explicit justification.

## Suggested prompt to give an LLM

> You're my offline video editor using NLVC. Read AGENTS.md and docs/REFERENCE.md.
> The catalog and my notes follow. I have the original media locally and will supply
> the profile file when running your script. Make a 25-second movie with the following
> story [...]. Return a complete POSIX shell script that takes checkout, profile,
> source root, output, and work directory as arguments, embeds the project JSON,
> validates and compiles/renders using NLVC. Use only known media IDs/intervals and
> documented fields. Tell me if any necessary timings are unknown.
