# Ituna

Ituna is a GPL-3.0 Linux music manager written in Python and PySide6. It brings
local music folders and Jellyfin libraries into one desktop library. It is not
affiliated with Apple.

## Current library module

- Connects to Jellyfin, authenticates, browses music libraries and playlists,
  searches tracks/artists, loads metadata and cover art, and streams audio for
  playback through a loopback-only proxy.
- Scans FLAC, MP3, AAC, M4A/ALAC, OGG, OGA, OPUS and WAV folders with Mutagen.
  Reads tags and embedded or adjacent cover art, identifies exact file duplicates,
  recursively scans nested and hidden folders (including directory symlinks while
  avoiding loops), imports M3U/M3U8/PLS playlists, and watches for filesystem changes.
- Combines source results into shared artist, album, track and playlist models.
- Plays local and streamed Jellyfin audio through Qt Multimedia, with a persistent
  top-mounted player bar, queue, seeking and volume. Albums and playlists open
  for inspection; playback starts only from an explicit play action or a
  double-click.
- Provides a navigable library sidebar, source filter, album artwork browser,
  sortable song tables, and locally persisted favorites. Context actions
  distinguish opening/exporting existing local files from permanent Jellyfin
  downloads. Jellyfin playback may retain a bounded temporary cache (512 MiB by
  default, configurable or disabled); it is separate from permanent downloads.
  Downloads are explicit, saved to a user-selected location, shown with progress
  and cancellation, and listed only after successful completion.
- Provides a Sync Review placeholder only. It does not yet compare device
  contents or apply changes.
- Performs scans and Jellyfin transfers outside the GUI thread. Credentials are
  not logged; Jellyfin errors include only bounded, redacted server messages.
  Remembered Jellyfin tokens use the desktop keyring when available. Long-running
  work is cancelled cooperatively during window shutdown, and Ctrl+C requests an
  orderly close.

- Local playlists can be created, renamed, duplicated, deleted, reordered,
  imported and exported as M3U/M3U8. Jellyfin and source-owned playlists remain
  read-only. Sync Review generates an independent, idempotent plan and supports
  an explicitly selected virtual directory for end-to-end simulation.
- Real iPod/iOS targets remain read-only and can only be inspected; no automatic
  iTunesDB, AFC, database or filesystem writes are enabled.

Jellyfin playback uses the server's audio stream endpoint and does not place
credentials in the local playback URL. A server-side 403 (including a possible
reverse-proxy/WAF block) is reported; Ituna does not attempt to bypass it.

Sources can be added and removed in the sidebar. The current source list is
session-only; it is not persisted between launches.

## Device detection (read-only)

The Devices view detects likely iPods from Apple USB descriptors and mounted
`iPod_Control` volumes. It reports an exact iPod generation only when a USB
descriptor explicitly provides one; otherwise identification is marked
approximate. Mounted-volume capacity and available space come from Linux
`statvfs`.

For iPhone/iPad and other devices exposed by usbmuxd, Ituna can use
`idevice_id`, `idevicepair list` and `ideviceinfo -s` from libimobiledevice.
Pairing status is read from the local pairing-record list; an unpaired device is
reported without attempting to pair. When pairing-record inspection is
unavailable, Ituna only attempts the simple, non-pairing `ideviceinfo -s` query.
Device storage is shown only when the device reports usable capacity values.
Ituna does not reveal device identifiers in the UI or logs.

On CachyOS/Arch Linux, optional system tools can be installed with:

```sh
sudo pacman -S systemd libimobiledevice usbmuxd
```

`systemd` provides `udevadm` for event-driven USB/volume detection; without it,
manual refresh remains available. `libimobiledevice` and the running `usbmuxd`
service enable iOS discovery. There are no additional Python dependencies for
device detection. `ifuse` is not used by this module.

Detection and inspection are strictly read-only. Ituna does not mount devices,
read or write iTunesDB, copy/delete media, change pairing, or synchronize
devices. See [device architecture and limits](docs/architecture.md#read-only-device-detection)
and the separate [iOS 6.1.3 research note](docs/ios6-research.md).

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

Device synchronization, iTunesDB reading/writing, conversion and iPhone
modifications are not implemented. Ituna does not write to or delete content
from devices.
