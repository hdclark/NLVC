#!/bin/sh
# Example agent deliverable using media made by run_demo.sh.
# sh agent_edit.sh /path/to/NLVC /path/to/profile.json /path/to/media movie.mp4 new-work-dir
set -eu
if [ "$#" -ne 5 ]; then
    echo "Usage: sh $0 NLVC_CHECKOUT PROFILE MEDIA_ROOT OUTPUT NEW_WORK_DIR" >&2
    exit 2
fi
repo=$1
profile=$2
media=$3
output=$4
work=$5
mkdir "$work"
cat > "$work/project.json" <<'JSON'
{
  "version": 1,
  "duration": 4,
  "assets": {
    "a": {"path": "first.mkv"},
    "b": {"path": "second.mkv"}
  },
  "video_tracks": [
    {"name": "Main", "clips": [
      {"asset": "a", "at": 0, "in": 1, "duration": 2.5},
      {"asset": "b", "at": 2, "in": 1, "duration": 2, "fade_in": 0.5}
    ]}
  ],
  "audio_tracks": [
    {"name": "Audio", "clips": [
      {"asset": "a", "at": 0, "in": 1, "duration": 2.5, "gain_db": -6, "fade_out": 0.5},
      {"asset": "b", "at": 2, "in": 1, "duration": 2, "gain_db": -6, "fade_in": 0.5}
    ]}
  ]
}
JSON
python3 "$repo/nlvc.py" validate "$work/project.json" --profile "$profile" --asset-root "$media"
python3 "$repo/nlvc.py" compile "$work/project.json" --profile "$profile" --asset-root "$media" \
    --output "$output" --script "$work/render.sh"
sh "$work/render.sh"
