from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

from ituna.domain.models import Track


class PlaybackController(QObject):
    current_track_changed = Signal(object)
    queue_changed = Signal(object)
    position_changed = Signal("qlonglong")
    duration_changed = Signal("qlonglong")
    playback_state_changed = Signal(object)
    error_occurred = Signal(str)
    track_requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self._queue: tuple[Track, ...] = ()
        self._index = -1
        self._resolving_track_id: str | None = None
        self.player.positionChanged.connect(
            lambda value: self.position_changed.emit(value)
        )
        self.player.durationChanged.connect(
            lambda value: self.duration_changed.emit(value)
        )
        self.player.playbackStateChanged.connect(
            lambda state: self.playback_state_changed.emit(state)
        )
        self.player.errorOccurred.connect(self._on_error)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        if not self.player.isAvailable():
            self.error_occurred.emit("Qt Multimedia no dispone de un backend de audio.")

    @property
    def queue(self) -> tuple[Track, ...]:
        return self._queue

    @property
    def current_track(self) -> Track | None:
        if 0 <= self._index < len(self._queue):
            return self._queue[self._index]
        return None

    def play_queue(self, tracks: tuple[Track, ...], start_index: int = 0) -> None:
        self._queue = tracks
        self.queue_changed.emit(self._queue)
        if not tracks:
            self._index = -1
            self._resolving_track_id = None
            self.player.stop()
            self.current_track_changed.emit(None)
            return
        if not 0 <= start_index < len(tracks):
            raise IndexError("Playback queue start index is out of range")
        self._index = start_index
        self._load_current()

    def queue_tracks(self, tracks: tuple[Track, ...]) -> None:
        if not tracks:
            return
        existing_ids = {track.id for track in self._queue}
        additions = tuple(track for track in tracks if track.id not in existing_ids)
        if not additions:
            return
        self._queue = (*self._queue, *additions)
        self.queue_changed.emit(self._queue)
        if self._index < 0:
            self._index = 0
            self._load_current()

    def play_index(self, index: int) -> None:
        if not 0 <= index < len(self._queue):
            raise IndexError("Playback queue index is out of range")
        self._index = index
        self._load_current()

    def toggle_play_pause(self) -> None:
        if self.current_track is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif not self.player.source().isEmpty():
            self.player.play()
        else:
            self._load_current()

    def next_track(self) -> None:
        if self._index + 1 < len(self._queue):
            self._index += 1
            self._load_current()

    def previous_track(self) -> None:
        if self.player.position() > 3000:
            self.player.setPosition(0)
        elif self._index > 0:
            self._index -= 1
            self._load_current()
        elif self.current_track is not None:
            self.player.setPosition(0)

    def seek(self, position_ms: int) -> None:
        if self.player.isSeekable():
            self.player.setPosition(max(0, min(position_ms, self.player.duration())))

    def set_volume(self, value: int) -> None:
        self.audio_output.setVolume(max(0.0, min(value / 100, 1.0)))

    def play_local_path(self, track_id: str, path: Path) -> None:
        track = self.current_track
        if track is None or track.id != track_id:
            return
        if not path.is_file():
            self.fail_track(track_id, f"No se encuentra el archivo de audio: {path}")
            return
        self._resolving_track_id = None
        self.player.setSource(QUrl.fromLocalFile(str(path.resolve())))
        self.player.play()

    def play_stream_url(self, track_id: str, url: str) -> None:
        track = self.current_track
        if track is None or track.id != track_id:
            return
        parsed_url = QUrl(url)
        if parsed_url.scheme() != "http" or parsed_url.host() != "127.0.0.1":
            self.fail_track(track_id, "La URL de transmisión local no es válida.")
            return
        self._resolving_track_id = None
        self.player.setSource(parsed_url)
        self.player.play()

    def fail_track(self, track_id: str, message: str) -> None:
        if self._resolving_track_id == track_id:
            self._resolving_track_id = None
        if self.current_track is not None and self.current_track.id == track_id:
            self.error_occurred.emit(message)

    def _load_current(self) -> None:
        track = self.current_track
        if track is None:
            return
        self.player.stop()
        self._resolving_track_id = None
        self.current_track_changed.emit(track)
        if track.location:
            self.play_local_path(track.id, Path(track.location))
            return
        if self._resolving_track_id != track.id:
            self._resolving_track_id = track.id
            self.track_requested.emit(track)

    def _on_error(self, _error: QMediaPlayer.Error, error_string: str) -> None:
        if error_string:
            self.error_occurred.emit(error_string)

    def _on_media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.next_track()

