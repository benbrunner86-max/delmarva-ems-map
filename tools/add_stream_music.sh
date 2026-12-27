#!/usr/bin/env bash
# Adds songs to the YouTube stream's random rotation. Run on the map server, with a folder or .zip of songs:
#   sudo bash tools/add_stream_music.sh ~/map-piano-songs.zip
# They're kept in /var/lib/delmarva/stream-music and play only in the stream's view of the map.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }
SRC="${1:-}"; DEST=/var/lib/delmarva/stream-music
[[ -e "$SRC" ]] || { echo "Usage: sudo bash tools/add_stream_music.sh <folder or .zip of songs>"; exit 1; }
mkdir -p "$DEST"
if [[ -f "$SRC" ]]; then
  TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
  python3 -m zipfile -e "$SRC" "$TMP"; SRC="$TMP"
fi
find "$SRC" -type f \( -iname '*.mp3' -o -iname '*.m4a' -o -iname '*.ogg' -o -iname '*.wav' \) -exec cp {} "$DEST/" \;
chown -R delmarva: "$DEST"
echo "In the stream's rotation now ($(ls "$DEST" | wc -l) songs):"; ls "$DEST"
