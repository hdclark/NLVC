#!/bin/sh
set -eu
# Run with: sh examples/run_demo.sh /path/to/new-demo-directory [profile.json]
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
work=${1:?Specify a new demo directory}
profile=${2:-"$repo/profiles/preview.json"}
mkdir "$work"
work=$(CDPATH='' cd -- "$work" && pwd)
ff=${FFMPEG:-ffmpeg}
for spec in first:440 second:660; do
    name=${spec%:*}
    tone=${spec#*:}
    pattern=testsrc2
    if [ "$name" = second ]; then pattern=smptebars; fi
    "$ff" -hide_banner -loglevel error -n -f lavfi -i "$pattern=size=320x180:rate=30" \
      -f lavfi -i "sine=frequency=$tone:sample_rate=48000" -t 6 \
      -c:v ffv1 -c:a pcm_s16le -threads 1 "$work/$name.mkv"
done
cp "$repo/examples/project.json" "$work/project.json"
python3 "$repo/nlvc.py" validate "$work/project.json" --profile "$profile"
python3 "$repo/nlvc.py" compile "$work/project.json" --profile "$profile" \
    --output "$work/demo.mp4" --script "$work/render.sh"
sh "$work/render.sh"
