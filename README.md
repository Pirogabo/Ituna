# Ituna

Ituna is a GPL-3.0 Linux music manager written in Python and PySide6. It brings
local music folders and Jellyfin libraries into one desktop library. It is not
affiliated with Apple.

## Current library module

- Connects to Jellyfin, authenticates, browses music libraries and playlists,
  searches tracks/artists, loads metadata and cover art, and downloads audio to a
  local cache for playback.
- Scans FLAC, MP3, AAC, M4A/ALAC, OGG, OGA, OPUS and WAV folders with Mutagen.
  Reads tags and embedded or adjacent cover art, identifies exact file duplicates,
  imports M3U/M3U8/PLS playlists, and watches for filesystem changes.
- Combines source results into shared artist, album, track and playlist models.
- Plays local and cached Jellyfin audio through Qt Multimedia, with a persistent
  player bar, queue, seeking and volume.
- Performs scans and Jellyfin transfers outside the GUI thread. Credentials are
  not logged; remembered Jellyfin tokens use the desktop keyring when available.

Sources can be added and removed in the sidebar. The current source list is
session-only; it is not persisted between launches.

## Development setup

Requires Python 3.11 or newer. Install the project and run it with:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m ituna
```

Qt Multimedia playback depends on the codecs available in the installed Qt
multimedia backend and system audio setup. FFmpeg/FFprobe conversion is planned,
but is not part of this library module. A Jellyfin server is needed to test a
real remote connection; automated integration tests use a local HTTP server.

Run unit and integration tests with:

```sh
.venv/bin/python -m unittest discover -v
```

See [the architecture decisions](docs/architecture.md) and the separate
[iOS 6.1.3 research note](docs/ios6-research.md). Device detection and sync,
iTunesDB writing, conversion and iPhone modifications are not implemented.
Ituna does not write to or delete content from devices.
