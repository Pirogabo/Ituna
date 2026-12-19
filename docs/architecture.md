# Ituna architecture

## Current module layout

```text
src/ituna/
  application/       Library catalog, local watcher and stable ports
  domain/            Source-independent music models
  sources/
    jellyfin/        Jellyfin REST client and catalog adapter
    local/           Mutagen scanner and filesystem adapter
  devices/
    adapters/        Read-only Linux iPod and libimobiledevice adapters
    services/        Discovery factory and udev event monitor
  media/             Qt Multimedia playback controller
  storage/           Keyring and application persistence
  ui/                PySide6 windows, views and presentation models
tests/
  unit/
  integration/
docs/
```

Device discovery and inspection are implemented as a read-only boundary.
Folder/device destinations, conversion and synchronization remain planned; no
device-write functionality exists.

## Dependency direction

`ui -> application -> domain`. Source adapters translate Jellyfin responses and
local filesystem metadata into the shared domain models. Domain code does not
import Qt, Jellyfin, Mutagen, FFmpeg or device-specific libraries. The UI starts
source scans and media transfers outside the GUI thread and receives typed
outcomes; local filesystem notifications are debounced before rescanning.

`MusicSource` defines source scanning, track downloads and artwork access.
`LibraryCatalog` owns the combined in-memory snapshot and search/selection
operations. `PlaybackController` uses Qt Multimedia for local files and receives
remote Jellyfin audio through a loopback-only HTTP proxy. The proxy keeps the
Jellyfin authorization header upstream and never embeds credentials in its URL.
`DeviceAdapter` is a separate protocol for device discovery and inspection;
`DeviceDiscoveryService` manages the adapter registry, deduplication, transitions
and adapter errors. No device action is routed through a music source.

Built-in adapters use Python `Protocol` contracts initially. Dynamic plugin loading
is deferred until at least two adapters exist; later entry points can register
implementations without adding arbitrary code execution to the initial app.

## Domain model

- `Artist`: stable source-independent ID and display name.
- `Album`: ID, title, artist IDs, optional release year and artwork URI.
- `Track`: ID, title, artist IDs, optional album, duration, genre, year, codec,
  bitrate, format, artwork URI, source identity, media type, byte size and
  local/remote item location.
- `Playlist`: ID, name, ordered track IDs and source identity.
- `MusicLibrary`: source-backed library identity, display name and collection type.
- `DuplicateGroup`: SHA-256 identity and track IDs for byte-identical local files.

IDs are strings so Jellyfin GUIDs, filesystem-derived identities and device track
IDs can coexist. Records are immutable. Adapters own mapping from native IDs and
metadata into these records; they do not leak API response dictionaries into views.
`LibrarySnapshot.combine` deduplicates source-independent collections by their
stable IDs.

`DeviceInfo` is the unified device model and deliberately has no track inventory:
optional model, firmware, capacity, free-space, filesystem and mount fields remain
absent when unavailable. Identification and storage each carry a confidence
(`confirmed`, `approximate` or `unavailable`). Connection states distinguish
connected, paired, unpaired, inaccessible and disconnected devices.

## Jellyfin connection boundary

The initial client uses Jellyfin's public system-information endpoint followed by
`POST /Users/AuthenticateByName`. Requests use the documented
`Authorization: MediaBrowser` client header, a bounded timeout and JSON bodies. Passwords
are only held for the authentication request. Returned access tokens are hidden
from object representations and are only persisted through the desktop keyring
when the user opts in. No fallback writes secrets to plain-text settings.
HTTP failures retain the status code and a bounded server message after sensitive
values are redacted; neither password nor token is included in logs.

`JellyfinSource` browses `/UserViews` and paginated `/Items`, enumerates playlists
through `/Items?IncludeItemTypes=Playlist`, and resolves their entries with
`/Playlists/{playlistId}/Items`. Playback streams from
`/Audio/{itemId}/stream?static=true`; explicit permanent downloads use
`/Items/{itemId}/Download`. Primary images use
`/Items/{itemId}/Images/Primary`. The client bounds requests, rejects redirects,
keeps access tokens in the `Authorization: MediaBrowser` header, and reports
connection/authentication failures without logging credentials. Endpoint and
response-field references: Jellyfin's
[SystemController](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/SystemController.cs),
[PublicSystemInfo model](https://github.com/jellyfin/jellyfin/blob/master/MediaBrowser.Model/System/PublicSystemInfo.cs),
and [UserController](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/UserController.cs).

## Local library and playback

The local adapter recursively scans supported audio extensions with Mutagen,
including hidden directories and directory symlinks. It tracks directory inodes
to avoid loops and repeated traversal. It reads common
Vorbis/ID3/MP4-compatible tags and embedded or adjacent artwork, and computes full
file SHA-256 digests to group exact duplicates. M3U, M3U8 and PLS entries are
resolved only to tracks present in that scanned source. `QFileSystemWatcher` changes are debounced before a new scan. Empty watch lists
are not passed to Qt; watch-limit errors are surfaced in the status bar.

## Worker cancellation and shutdown

Library scans, Jellyfin transfers, device discovery and artwork decoding run away
from the GUI thread. Worker operations accept cooperative cancellation checks;
network reads remain bounded by the configured request timeout. Closing the main
window stops timers and watchers, requests cancellation, and completes shutdown
asynchronously after active work exits, without blocking the GUI thread. Artwork
is decoded and scaled as `QImage` in the worker pool; `QPixmap` creation and widget
updates remain on the GUI thread. Ctrl+C is routed to the same orderly shutdown.
The authentication dialog also cancels its request before closing and clears its
password field when its worker finishes.

Qt Multimedia is the only playback engine in this module. Codec support depends
on the active Qt backend and installed runtime. Jellyfin audio streams through
the loopback proxy. A bounded temporary playback cache (512 MiB by default,
configurable to 0 to disable) stores only complete responses that fit the limit;
it is evicted by least-recent modification time and is not a permanent download
library. The Downloads view lists only explicit downloads to a user-selected
location, recorded in an atomically replaced manifest. Playback proxy failures
are surfaced in the status bar; HTTP 403 diagnostics are redacted and may
indicate a reverse proxy or WAF rejecting the request. Ituna does not attempt
browser impersonation or bypass such controls. No real Jellyfin server has been
validated as part of this implementation. There is no transcoding or format
conversion in this module.

## Library presentation

The main window keeps navigation and source filtering in a persistent sidebar,
with a top toolbar and a compact playback bar above the resizable library
workspace. The optional queue shares a `QSplitter` with the current view. Album
art is decoded and bounded to 512 pixels in the worker pool; the GUI thread only
creates display pixmaps and updates visible cards.

`TrackTableModel` is the Qt presentation model for song collections and album,
artist and playlist details. Its user role retains the domain `Track`, while
column visibility and sorting stay in the view/model boundary. Selecting an
album or playlist only populates its inspector; explicit play actions and
double-clicks are the playback triggers. Global search is source-filtered and
returns tracks matching track metadata, artists, albums or playlist names.

Favorites are stable track IDs persisted as an atomically replaced JSON list
under the application configuration directory. Corrupt or inaccessible data is
surfaced instead of being overwritten. Permanent download records are stored
separately under the application data directory. Shuffle and repeat controls are
not exposed because the current `PlaybackController` does not implement those
operations; this UI change does not modify the audio engine.

Song tables stretch visible columns across the available viewport. Their header
context menu controls column visibility. Track context menus offer permanent
downloads for Jellyfin items and open-location/export actions for existing local
files. Downloads run outside the GUI thread, support cancellation, stage media
through a `.part` file, and enter the persistent manifest only after transfer
completion.

## Playlist and synchronization module

The local playlist model is immutable in the domain but carries an explicit
`mutable` flag. Local playlists are persisted separately as JSON and can be
created, renamed, duplicated, deleted, reordered and exported/imported as M3U.
Jellyfin and M3U playlists discovered from sources remain source-owned and are
not rewritten through this interface.

`SyncPlanner` is independent of PySide6 and compares ordered playlist track IDs
with source tracks and persisted device mappings. Local files are fingerprinted
by SHA-256; remote items use their source and native item identity as evidence.
It produces copy/playlist operations, missing-source and unmatched-track conflicts,
and required/free-byte summaries. Replanning is idempotent: an existing mapping
prevents a second copy operation.

`VirtualSyncTarget` is the only demonstrably writable sync implementation. It
copies files into an explicitly selected directory, writes a local inventory and
preserves playlist order. Real iPod and iOS adapters expose only detection,
metadata and storage inspection; they do not implement any `WRITE_MEDIA`,
`WRITE_PLAYLISTS`, database or mount-write capability.

## Read-only device detection

The Linux discovery factory registers independent `IOSAdapter` and
`IPodAdapter` implementations. The common `DeviceAdapter` protocol exposes
`discover()` and `inspect()`; the registry rejects duplicate adapter IDs.
`DeviceDiscoveryService` de-duplicates stable IDs, reports new/disconnected
devices, and preserves a previously known device as inaccessible rather than
claiming it disconnected when an adapter reports an error.

The iPod adapter reads USB descriptors from sysfs, mounted filesystems from
`/proc/self/mountinfo`, and storage through `statvfs`. A mounted volume containing
`iPod_Control` is evidence of an iPod-family device; no iTunesDB is opened.
When sysfs provides a USB serial, it is used only as input to a one-way hash for
an opaque device ID; otherwise the USB topology path is the fallback identity.
Unmounted devices can only be called likely iPods when their Apple USB product
descriptor says “iPod”. A specific classic/mini/nano generation is not inferred
unless the descriptor explicitly names it. An iPod touch is excluded from that heuristic; libimobiledevice can enumerate it
as an iOS device when its tools are available.

The iOS adapter uses the libimobiledevice command-line interfaces because this
Python environment has no libimobiledevice bindings. `idevice_id -l` enumerates
connected device IDs, `idevicepair list` reads local pairing records, and
`ideviceinfo -s` requests information without initiating pairing. Raw UDIDs are
kept only in adapter memory to make the query, then represented internally by a
one-way opaque ID; they are not shown or logged. If the pairing-record list is
unavailable, only the simple `ideviceinfo -s` query is attempted. No pair,
validate, unpair, ifuse, mount or AFC operation is invoked. Storage values are
accepted only when reported and validated; filesystem and mount point are not
queried for iOS.

`udevadm monitor` watches USB and block-device events and debounces refreshes.
If `udevadm` is unavailable or monitoring fails, manual refresh remains
available. Detection runs on a worker thread; device metadata never blocks the
Qt event loop. Python dependencies are unchanged. Linux installations may
optionally provide `udevadm` (from systemd) and libimobiledevice plus a running
usbmuxd service for iOS detection. `ifuse` is not required or used.

The device view reports connection state, detected metadata, storage confidence,
the last refresh time and adapter errors. No media listing or device library
inspection is implemented. No files are created, copied, removed or modified on
a device; there is no iTunesDB support or synchronization yet.

## Media conversion

FFmpeg/FFprobe are external executables, not Python libraries. A later media
service will select a conversion profile, hash source identity plus profile into a
cache key, stage output to a temporary file, and use FFprobe/Mutagen validation
before making it available to sync planning. Album artwork extraction/embedding is
profile- and container-dependent and will be tested separately. The app will not
re-encode already compatible files without a reason.

## Device sync safety

The iPod backend will be an adapter around a narrow, reviewed subset of iOpenPod's
Python `iPodDB` implementation (not libgpod), under GPL-3.0-or-later, subject to
preserving upstream notices and recording the imported files. The serializer and
upstream architectural boundaries are documented in
[iOpenPod's writer](https://github.com/TheRealSavi/iOpenPod/blob/main/src/iPodDB/iTunesDB/writer/write_iTunesDB.py)
and [source architecture](https://github.com/TheRealSavi/iOpenPod/blob/main/docs/source_architecture.md).
No upstream source has been copied into Ituna yet. The current discovery module
is read-only and does not read iTunesDB; a future writer remains a separate,
reviewed feature.
Sync plans will expose additions, changes and removals, estimate required bytes,
and leave removals unchecked by default. A confirmed apply will back up the
database, stage/verify media, validate the candidate database, and publish the
database last. Interrupted operations need a recoverable journal. No real-device
write is part of the current milestone.

## Future device-to-Jellyfin metadata import

This is a design constraint for a future, separate feature; no device metadata
import is implemented. A safe pipeline should first copy/read device metadata
without changing the device, then present proposed edits to the user before
updating Jellyfin. Matching must retain evidence and confidence (for example
device track identifiers, file hashes, duration and normalized tags), and
ambiguous matches must require manual resolution. Ituna should keep a stable
mapping between device/source IDs and Jellyfin item IDs, capture a baseline,
show per-field before/after values and conflicts, and apply only explicitly
confirmed changes. The operation should be incremental and idempotent, with a
journal sufficient to report partial failures and retry safely. This workflow
must remain independent of device synchronization; it must not imply that
editing Jellyfin changes or refreshes an attached device library.

## Verification gates

Unit tests cover model invariants, catalog search, local tag/artwork/duplicate and
playlist scanning, device adapters and event parsing. Integration tests use an
in-process HTTP server for Jellyfin, temporary audio libraries, Qt Multimedia
playback and a simulated device discovery UI. Device database publication must
have parser round-trip and corruption/interrupt recovery tests before a future
device-write feature is enabled. A real iPod remains a manual, opt-in acceptance
target after those automated gates pass.

