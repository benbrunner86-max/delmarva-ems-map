# Background music

Put piano tracks here (.mp3, .m4a, .ogg or .wav). The map plays them shuffled, in a loop.

Use only YouTube Audio Library tracks marked **Attribution required** (Creative Commons
Attribution 4.0). Those may be used outside YouTube as long as the artist is credited, and the map
shows the credit while each track plays. Tracks with the standard Audio Library license are for
YouTube videos only, so don't add them.

**Stream-only songs:** standard-license tracks may play in the YouTube stream. Put those on the map server
in `/var/lib/delmarva/stream-music` (`sudo bash tools/add_stream_music.sh <folder>`), never in this
public repository. Only the stream's view of the map plays them; the regular map page doesn't.

List each track's credit in `credits.json`, keyed by file name, for example:

    {"Quiet Morning.mp3": {"title": "Quiet Morning", "artist": "Example Artist",
                           "license": "CC BY 4.0"}}

The credit text YouTube Studio gives you for a track can be pasted as `"credit"` instead.

## Tracks in this folder

From the YouTube Audio Library, Creative Commons Attribution 4.0
(https://creativecommons.org/licenses/by/4.0/), unmodified:

- "Jazz Tranquilo com Piano para Relaxar" and "Piano Classico para Dormir" by Musica Instrumental Bonita
- "Melancholic jazz with piano in the background" and "Romantic with piano to relax" by Musics For everyday
