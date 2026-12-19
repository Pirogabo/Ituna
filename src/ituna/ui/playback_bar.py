from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from ituna.media.player import PlaybackController


class PlaybackBar(QFrame):
    queue_toggled = Signal(bool)

    def __init__(
        self, playback: PlaybackController, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("playbackBar")
        self.setMaximumHeight(66)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 5, 16, 5)
        layout.setSpacing(8)

        self.cover_label = QLabel()
        self.cover_label.setFixedSize(44, 44)
        self.cover_label.setAccessibleName("Portada de la canción actual")
        layout.addWidget(self.cover_label)
        track_info = QVBoxLayout()
        self.track_title = QLabel("Nada en reproducción")
        self.track_title.setMaximumWidth(205)
        self.track_artist = QLabel("")
        self.track_artist.setMaximumWidth(205)
        self.track_artist.setObjectName("playbackArtist")
        track_info.addWidget(self.track_title)
        track_info.addWidget(self.track_artist)
        track_info.setSpacing(1)
        track_info.setContentsMargins(2, 0, 8, 0)
        layout.addLayout(track_info)

        self.previous_button = self._player_button(
            QStyle.StandardPixmap.SP_MediaSkipBackward, "Anterior"
        )
        self.play_button = self._player_button(
            QStyle.StandardPixmap.SP_MediaPlay, "Reproducir"
        )
        self.next_button = self._player_button(
            QStyle.StandardPixmap.SP_MediaSkipForward, "Siguiente"
        )
        layout.addWidget(self.previous_button)
        layout.addWidget(self.play_button)
        layout.addWidget(self.next_button)
        self.current_time = QLabel("0:00")
        self.current_time.setObjectName("playbackTime")
        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 0)
        self.progress.setMinimumWidth(80)
        self.progress.setAccessibleName("Progreso de reproducción")
        self.progress.sliderMoved.connect(playback.seek)
        layout.addWidget(self.current_time)
        layout.addWidget(self.progress, 1)
        self.total_time = QLabel("0:00")
        self.total_time.setObjectName("playbackTime")
        layout.addWidget(self.total_time)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(75)
        self.volume.setMaximumWidth(92)
        self.volume.setAccessibleName("Volumen")
        self.volume.valueChanged.connect(playback.set_volume)
        playback.set_volume(75)
        layout.addWidget(self.volume)
        self.queue_button = QPushButton("Cola")
        self.queue_button.setObjectName("queueToggle")
        self.queue_button.setCheckable(True)
        self.queue_button.setAccessibleName("Mostrar cola de reproducción")
        self.queue_button.toggled.connect(self.queue_toggled)
        layout.addWidget(self.queue_button)
        self.previous_button.clicked.connect(playback.previous_track)
        self.play_button.clicked.connect(playback.toggle_play_pause)
        self.next_button.clicked.connect(playback.next_track)

    @staticmethod
    def _player_button(
        icon: QStyle.StandardPixmap, name: str
    ) -> QPushButton:
        button = QPushButton()
        button.setIcon(QApplication.style().standardIcon(icon))
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setFixedSize(34, 34)
        return button
