# Ituna architecture

## Current module layout

```text
src/ituna/
  application/       Library catalog, local watcher and stable ports
  domain/            Source-independent music and device models
  sources/
    jellyfin/        Jellyfin REST client and catalog adapter
    local/           Mutagen scanner and filesystem adapter
  destinations/
    ipod/            Future iPodDB-backed device adapter
    folder/          Future generic folder destination
  media/             Qt Multimedia playback controller
  storage/           Keyring and application persistence
  ui/                PySide6 windows, views and presentation models
tests/
  unit/
  integration/
docs/
```

The iPod, folder destination, conversion and device-sync components remain planned
boundaries; no device-write functionality exists.

## Dependency direction

`ui -> application -> domain`. Source adapters translate Jellyfin responses and
local filesystem metadata into the shared domain models. Domain code does not
import Qt, Jellyfin, Mutagen, FFmpeg or device-specific libraries. The UI starts
source scans and media transfers outside the GUI thread and receives typed
outcomes; local filesystem notifications are debounced before rescanning.

`MusicSource` defines source scanning, track downloads and artwork access.
`LibraryCatalog` owns the combined in-memory snapshot and search/selection
operations. `PlaybackController` uses Qt Multimedia for local files and asks the
UI to resolve remote tracks into an authenticated local cache before playback.
`MusicDestination` remains a future boundary for device inspection and sync.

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
- `Device`: ID, display name, device kind, capacity/free bytes and track IDs.
- `MusicLibrary`: source-backed library identity, display name and collection type.
- `DuplicateGroup`: SHA-256 identity and track IDs for byte-identical local files.

IDs are strings so Jellyfin GUIDs, filesystem-derived identities and device track
IDs can coexist. Records are immutable. Adapters own mapping from native IDs and
metadata into these records; they do not leak API response dictionaries into views.
`LibrarySnapshot.combine` deduplicates source-independent collections by their
stable IDs.

## Jellyfin connection boundary

The initial client uses Jellyfin's public system-information endpoint followed by
`POST /Users/AuthenticateByName`. Requests use the documented
`X-Emby-Authorization` client header, a bounded timeout and JSON bodies. Passwords
are only held for the authentication request. Returned access tokens are hidden
from object representations and are only persisted through the desktop keyring
when the user opts in. No fallback writes secrets to plain-text settings.

`JellyfinSource` browses `/UserViews` and paginated `/Items`, enumerates playlists
through `/Items?IncludeItemTypes=Playlist`, and resolves their entries with
`/Playlists/{playlistId}/Items`. Audio downloads use `/Items/{itemId}/Download`;
primary images use `/Items/{itemId}/Images/Primary`. The client bounds requests,
rejects redirects, keeps access tokens in the `X-Emby-Token` header, and reports
connection/authentication failures without logging credentials. Endpoint and
response-field references: Jellyfin's
[SystemController](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/SystemController.cs),
[PublicSystemInfo model](https://github.com/jellyfin/jellyfin/blob/master/MediaBrowser.Model/System/PublicSystemInfo.cs),
and [UserController](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/UserController.cs).

## Local library and playback

The local adapter scans supported audio extensions with Mutagen, reads common
Vorbis/ID3/MP4-compatible tags and embedded or adjacent artwork, and computes full
file SHA-256 digests to group exact duplicates. M3U, M3U8 and PLS entries are
resolved only to tracks present in that scanned source. `QFileSystemWatcher`
changes are debounced before a new scan. Watch-limit errors are surfaced in the
status bar.

Qt Multimedia is the only playback engine in this module. Codec support depends
on the active Qt backend and installed runtime. Jellyfin audio is downloaded to a
cache before playback so credentials never need to be embedded in a media URL.
There is no transcoding or format conversion in this module.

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
No upstream source has been copied into Ituna yet. Detection and read-only inventory precede all writes.
Sync plans will expose additions, changes and removals, estimate required bytes,
and leave removals unchecked by default. A confirmed apply will back up the
database, stage/verify media, validate the candidate database, and publish the
database last. Interrupted operations need a recoverable journal. No real-device
write is part of the current milestone.

## Verification gates

Unit tests cover model invariants, catalog search, local tag/artwork/duplicate and
playlist scanning. Integration tests use an in-process HTTP server for Jellyfin,
temporary audio libraries and Qt Multimedia playback. Device database publication
must have parser round-trip and corruption/interrupt recovery tests before the
future device feature is enabled. A real iPod remains a manual, opt-in acceptance
target after those automated gates pass.

