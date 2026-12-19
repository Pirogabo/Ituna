# Research note: iPhone 4 / iOS 6.1.3 (not implemented)

## Status

Investigation only. Ituna does not currently mount, modify or synchronize an
iPhone. In particular, a successful copy into the media directory does not prove
that the native Music app will index or play those files.

## Current Linux inspection boundary

Ituna's device module can enumerate a connected iOS device through
libimobiledevice when `idevice_id` and `usbmuxd` are available. It checks local
pairing records with `idevicepair list`; an unpaired device is reported without
starting a pairing handshake. For an available pairing, `ideviceinfo -s` is used
for basic metadata, and the optional disk-usage query is accepted only when it
returns valid capacity values. If the pairing-record command is unavailable,
only the simple `ideviceinfo -s` mode is attempted. This is inspection, not
library access.

The module does not invoke `ifuse`, AFC2, SSH, `idevicepair pair/validate`, mount
commands or any library-writing API. It does not read
`MediaLibrary.sqlitedb`, media files or artwork records, and cannot make claims
about how the native Music app reloads a library. The iOS filesystem and mount
point are intentionally left unavailable.

## Questions to resolve

1. Which AFC service is exposed by a jailbroken iOS 6.1.3 device, and does
   `ifuse --root` require AFC2 and a specific `usbmuxd`/libimobiledevice setup?
2. Is `/var/mobile/Media/iTunes_Control/iTunes/MediaLibrary.sqlitedb` the
   authoritative native library for this exact OS/device, and what companion
   databases, artwork records and checksums must remain consistent?
3. Does the library schema vary by iOS release or device? Can changes be generated
   by a supported tool/library rather than hand-editing undocumented tables?
4. What exact service, notification or reboot/respring action makes the stock Music
   app reload a changed library? Does the reload survive a device restart?
5. Can files be copied into VLC's app container through `ifuse --documents`
   reliably, and what restrictions apply to VLC's document sharing configuration?

## Safe investigation plan

- Capture device model, exact iOS build, jailbreak, AFC services and mount paths
  from a test device before relying on any path.
- Make a full, independently verified backup before inspecting databases. Work on
  copied database files and record schema/version, indexes, triggers and related
  artwork tables.
- Use a disposable device state and a tiny known-good media set. Compare a
  baseline library created by the native app with an experimentally changed copy.
- Test native Music recognition and playback across app restart and device reboot;
  document an explicit recovery path before considering any write workflow.
- Keep VLC document copy as a separate fallback destination; do not describe it as
  native Music synchronization.

No schema edits or library-reload mechanism are considered verified by this note.

Future device-to-Jellyfin metadata import is also unimplemented. It should use a
separate review flow with match-confidence evidence, stable device-to-Jellyfin
ID mapping, per-field conflict previews and explicit confirmation. An import
must never be treated as proof that the native iOS Music database has been
updated or reloaded.

