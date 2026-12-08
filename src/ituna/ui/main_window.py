from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (
    QObject,
    QRunnable,
    QStandardPaths,
    QSize,
    Qt,
    QThread,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QListView,
    QMainWindow,
    QPushButton,
    QSlider,
    QSizePolicy,
    QStyle,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ituna.application.library import LibraryCatalog
from ituna.application.local_watch import LocalLibraryWatcher
from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track
from ituna.media.player import PlaybackController
from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import JellyfinClient, JellyfinError
from ituna.sources.local.scanner import LocalLibrarySource, LocalScanError
from ituna.ui.connect_dialog import ConnectDialog


class _SourceScanWorker(QThread):
    loaded = Signal(str, object, object)
    failed = Signal(str, str)

    def __init__(self, source: JellyfinSource | LocalLibrarySource) -> None:
        super().__init__()
        self.source = source

    def run(self) -> None:
        try:
            snapshot = self.source.scan()
        except (JellyfinError, LocalScanError, OSError, ValueError) as error:
            self.failed.emit(self.source.source_id, str(error))
            return
        warnings = getattr(self.source, "scan_warnings", ())
        self.loaded.emit(self.source.source_id, snapshot, warnings)


class _MediaDownloadWorker(QThread):
    downloaded = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, source: JellyfinSource, track: Track) -> None:
        super().__init__()
        self.source = source
        self.track = track

    def run(self) -> None:
        try:
            path = self.source.cached_track_path(self.track)
            if not path.is_file() or path.stat().st_size == 0:
                self.source.download_track(self.track, path)
        except (JellyfinError, OSError, ValueError) as error:
            self.failed.emit(self.track.id, str(error))
            return
        self.downloaded.emit(self.track.id, path)


class _ArtworkSignals(QObject):
    finished = Signal(str, str, str, object, str, object)


class _ArtworkTask(QRunnable):
    def __init__(
        self,
        album_id: str,
        source: JellyfinSource,
        item_id: str,
        signals: _ArtworkSignals,
    ) -> None:
        super().__init__()
        self.album_id = album_id
        self.source = source
        self.item_id = item_id
        self.signals = signals
        self.setAutoDelete(False)

    def run(self) -> None:
        try:
            image = self.source.artwork(self.item_id)
        except (JellyfinError, OSError, ValueError) as error:
            self.signals.finished.emit(
                self.album_id,
                self.source.source_id,
                self.item_id,
                None,
                str(error),
                self,
            )
            return
        self.signals.finished.emit(
            self.album_id, self.source.source_id, self.item_id, image, "", self
        )


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Ituna")
        self.resize(1240, 800)
        self.setMinimumSize(900, 600)
        self.catalog = LibraryCatalog()
        self._sources: dict[str, JellyfinSource | LocalLibrarySource] = {}
        self._source_names: dict[str, str] = {}
        self._watchers: dict[str, LocalLibraryWatcher] = {}
        self._scan_workers: dict[str, _SourceScanWorker] = {}
        self._pending_rescans: set[str] = set()
        self._download_workers: dict[str, _MediaDownloadWorker] = {}
        self._art_tasks: set[_ArtworkTask] = set()
        self._requested_art: set[tuple[str, str]] = set()
        self._loaded_art: set[tuple[str, str]] = set()
        self._failed_art: set[tuple[str, str]] = set()
        self._album_pixmaps: dict[str, QPixmap] = {}
        self._displayed_tracks: tuple[Track, ...] = ()
        self._current_page = 0
        self._searching = False

        self.playback = PlaybackController(self)
        self._art_pool = QThreadPool(self)
        self._art_pool.setMaxThreadCount(4)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._apply_search)
        self._artwork_timer = QTimer(self)
        self._artwork_timer.setSingleShot(True)
        self._artwork_timer.setInterval(75)
        self._artwork_timer.timeout.connect(self._request_album_artwork)

        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        sidebar = self._build_sidebar()
        content = self._build_content()
        root_layout.addWidget(sidebar)
        root_layout.addWidget(content, 1)
        self.setCentralWidget(root)
        self._connect_playback()
        self._select_page(0)
        self._refresh_views()

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(224)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(20, 24, 16, 20)
        layout.setSpacing(8)

        brand = QLabel("Ituna")
        brand.setStyleSheet("font-size: 24px; font-weight: 700;")
        subtitle = QLabel("TU MÚSICA, EN TODAS PARTES")
        subtitle.setStyleSheet("font-size: 9px; letter-spacing: 1px;")
        layout.addWidget(brand)
        layout.addWidget(subtitle)
        layout.addSpacing(24)
        layout.addWidget(self._section_label("BIBLIOTECA"))

        self._page_names = (
            "Inicio",
            "Artistas",
            "Álbumes",
            "Canciones",
            "Playlists",
            "Dispositivos",
            "Sync Review",
        )
        self._navigation: list[QPushButton] = []
        for index, name in enumerate(self._page_names):
            button = QPushButton(name)
            button.setFlat(True)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet("text-align: left; padding: 9px 10px;")
            button.clicked.connect(
                lambda checked=False, page=index: self._select_page(page)
            )
            self._navigation.append(button)
            layout.addWidget(button)

        layout.addSpacing(22)
        layout.addWidget(self._section_label("FUENTES"))
        self.source_empty_label = QLabel("Aún no hay fuentes")
        self.source_empty_label.setWordWrap(True)
        layout.addWidget(self.source_empty_label)
        self.source_list = QListWidget()
        self.source_list.setMaximumHeight(120)
        self.source_list.setFrameShape(QFrame.Shape.NoFrame)
        self.source_list.setVisible(False)
        layout.addWidget(self.source_list)
        layout.addStretch(1)

        add_folder = QPushButton("Añadir carpeta local")
        add_folder.clicked.connect(self._add_local_folder)
        layout.addWidget(add_folder)
        remove_source = QPushButton("Quitar fuente seleccionada")
        remove_source.clicked.connect(self._remove_selected_source)
        layout.addWidget(remove_source)
        connect = QPushButton("Conectar Jellyfin")
        connect.clicked.connect(self._connect_jellyfin)
        layout.addWidget(connect)
        return sidebar

    def _build_content(self) -> QWidget:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(34, 26, 34, 24)
        layout.setSpacing(18)

        toolbar = QHBoxLayout()
        self.page_title = QLabel("Inicio")
        self.page_title.setStyleSheet("font-size: 25px; font-weight: 650;")
        toolbar.addWidget(self.page_title)
        toolbar.addStretch(1)
        self.search_field = QLineEdit()
        self.search_field.setPlaceholderText("Buscar artistas, álbumes y canciones")
        self.search_field.setClearButtonEnabled(True)
        self.search_field.setMaximumWidth(360)
        self.search_field.textChanged.connect(self._schedule_search)
        toolbar.addWidget(self.search_field)
        layout.addLayout(toolbar)

        body = QHBoxLayout()
        self._page_stack = QStackedWidget()
        self._page_stack.addWidget(self._build_home_page())
        self._artist_page, self.artist_list, self.artist_empty = self._build_list_page(
            "Aún no hay artistas. Añade una carpeta o conecta Jellyfin."
        )
        self._album_page, self.album_list, self.album_empty = self._build_list_page(
            "Tus álbumes y sus portadas aparecerán aquí."
        )
        self.album_list.setViewMode(QListView.ViewMode.IconMode)
        self.album_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.album_list.setMovement(QListView.Movement.Static)
        self.album_list.setWrapping(True)
        self.album_list.setIconSize(QSize(148, 148))
        self.album_list.setGridSize(QSize(184, 210))
        self.album_list.setUniformItemSizes(True)
        self.album_list.verticalScrollBar().valueChanged.connect(
            lambda _value: self._artwork_timer.start()
        )
        self._song_page, self.song_list, self.song_empty = self._build_list_page(
            "No hay canciones en la biblioteca."
        )
        self._playlist_page, self.playlist_list, self.playlist_empty = (
            self._build_list_page("No hay playlists disponibles.")
        )
        for page in (
            self._artist_page,
            self._album_page,
            self._song_page,
            self._playlist_page,
            self._build_empty_page(
                "La detección de dispositivos se añadirá en una fase posterior."
            ),
            self._build_empty_page(
                "Sync Review llegará con el soporte de dispositivos. "
                "Esta versión no escribe en dispositivos."
            ),
        ):
            self._page_stack.addWidget(page)
        body.addWidget(self._page_stack, 1)
        body.addWidget(self._build_queue_panel())
        layout.addLayout(body, 1)
        layout.addWidget(self._build_player_bar())

        self.artist_list.itemDoubleClicked.connect(self._play_artist)
        self.album_list.itemDoubleClicked.connect(self._play_album)
        self.song_list.itemDoubleClicked.connect(self._play_song)
        self.playlist_list.itemDoubleClicked.connect(self._play_playlist)
        return content

    def _build_home_page(self) -> QWidget:
        page = QFrame()
        page.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(34, 30, 34, 30)
        layout.addStretch(1)
        eyebrow = QLabel("TU BIBLIOTECA MUSICAL")
        eyebrow.setStyleSheet("font-size: 10px; font-weight: 600; letter-spacing: 1px;")
        headline = QLabel("Toda tu música.\nUn solo lugar.")
        headline.setStyleSheet("font-size: 32px; font-weight: 700;")
        description = QLabel(
            "Conecta Jellyfin o añade una carpeta local para explorar y reproducir música."
        )
        description.setWordWrap(True)
        description.setStyleSheet("font-size: 14px;")
        layout.addWidget(eyebrow)
        layout.addWidget(headline)
        layout.addWidget(description)
        actions = QHBoxLayout()
        connect = QPushButton("Conectar Jellyfin")
        connect.clicked.connect(self._connect_jellyfin)
        local = QPushButton("Añadir carpeta local")
        local.clicked.connect(self._add_local_folder)
        actions.addWidget(connect)
        actions.addWidget(local)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.library_summary = QLabel("Sin fuentes conectadas.")
        layout.addWidget(self.library_summary)
        layout.addStretch(1)
        page.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        return page

    @staticmethod
    def _build_list_page(
        empty_text: str,
    ) -> tuple[QWidget, QListWidget, QLabel]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        empty = QLabel(empty_text)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        listing = QListWidget()
        listing.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(empty, 1)
        layout.addWidget(listing, 1)
        return page, listing, empty

    @staticmethod
    def _build_empty_page(message: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        label = QLabel(message)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        layout.addStretch(1)
        layout.addWidget(label)
        layout.addStretch(1)
        return page

    def _build_queue_panel(self) -> QFrame:
        panel = QFrame()
        panel.setFrameShape(QFrame.Shape.StyledPanel)
        panel.setFixedWidth(250)
        panel.setVisible(False)
        layout = QVBoxLayout(panel)
        title = QLabel("Cola de reproducción")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.queue_list = QListWidget()
        self.queue_list.itemDoubleClicked.connect(self._play_queued_item)
        layout.addWidget(title)
        layout.addWidget(self.queue_list, 1)
        self._queue_panel = panel
        return panel

    def _build_player_bar(self) -> QFrame:
        player = QFrame()
        player.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QHBoxLayout(player)
        layout.setContentsMargins(12, 8, 12, 8)
        self.cover_label = QLabel()
        self.cover_label.setFixedSize(48, 48)
        layout.addWidget(self.cover_label)
        track_info = QVBoxLayout()
        self.track_title = QLabel("Nada en reproducción")
        self.track_artist = QLabel("")
        self.track_artist.setStyleSheet("font-size: 11px;")
        track_info.addWidget(self.track_title)
        track_info.addWidget(self.track_artist)
        track_info.setContentsMargins(0, 0, 4, 0)
        layout.addLayout(track_info)

        self.previous_button = self._player_button(
            QStyle.StandardPixmap.SP_MediaSkipBackward, "Anterior"
        )
        self.play_button = self._player_button(QStyle.StandardPixmap.SP_MediaPlay, "Play")
        self.next_button = self._player_button(
            QStyle.StandardPixmap.SP_MediaSkipForward, "Siguiente"
        )
        layout.addWidget(self.previous_button)
        layout.addWidget(self.play_button)
        layout.addWidget(self.next_button)
        self.current_time = QLabel("0:00")
        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 0)
        self.progress.sliderMoved.connect(self.playback.seek)
        layout.addWidget(self.current_time)
        layout.addWidget(self.progress, 1)
        self.total_time = QLabel("0:00")
        layout.addWidget(self.total_time)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(75)
        self.volume.setMaximumWidth(110)
        self.volume.valueChanged.connect(self.playback.set_volume)
        self.playback.set_volume(75)
        layout.addWidget(self.volume)
        self.queue_button = QPushButton("Cola")
        self.queue_button.setCheckable(True)
        self.queue_button.toggled.connect(self._queue_panel.setVisible)
        layout.addWidget(self.queue_button)
        self.previous_button.clicked.connect(self.playback.previous_track)
        self.play_button.clicked.connect(self.playback.toggle_play_pause)
        self.next_button.clicked.connect(self.playback.next_track)
        return player

    def _connect_playback(self) -> None:
        self.playback.current_track_changed.connect(self._on_current_track)
        self.playback.queue_changed.connect(self._on_queue_changed)
        self.playback.position_changed.connect(self._on_position)
        self.playback.duration_changed.connect(self._on_duration)
        self.playback.playback_state_changed.connect(self._on_playback_state)
        self.playback.error_occurred.connect(
            lambda message: self.statusBar().showMessage(f"Error de audio: {message}", 10000)
        )
        self.playback.track_requested.connect(self._download_for_playback)

    @staticmethod
    def _player_button(icon: QStyle.StandardPixmap, name: str) -> QPushButton:
        button = QPushButton()
        button.setIcon(QApplication.style().standardIcon(icon))
        button.setAccessibleName(name)
        return button

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-size: 10px; font-weight: 600; letter-spacing: 1px;")
        return label

    def _select_page(self, index: int) -> None:
        if self.search_field.text():
            self.search_field.clear()
        self._searching = False
        self._current_page = index
        self.page_title.setText(self._page_names[index])
        self._page_stack.setCurrentIndex(index)
        self._highlight_navigation(index)
        if index == 2:
            self._artwork_timer.start()

    def _highlight_navigation(self, index: int) -> None:
        for page_index, button in enumerate(self._navigation):
            button.setChecked(page_index == index)
            button.setStyleSheet(
                "text-align: left; padding: 9px 10px; font-weight: "
                + ("600;" if page_index == index else "400;")
            )

    def _connect_jellyfin(self) -> None:
        dialog = ConnectDialog(self)
        if dialog.exec() != ConnectDialog.DialogCode.Accepted or dialog.session is None:
            return
        client = JellyfinClient(dialog.server.text())
        source = JellyfinSource(client, dialog.session, self._cache_directory())
        self._add_source(
            source,
            dialog.session.server.server_name or dialog.server.text(),
        )
        self.statusBar().showMessage(
            f"Sesión iniciada como {dialog.session.username}; cargando biblioteca…",
            7000,
        )

    def _add_local_folder(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "Añadir carpeta musical")
        if not directory:
            return
        try:
            source = LocalLibrarySource(Path(directory), self._cache_directory())
        except ValueError as error:
            self.statusBar().showMessage(str(error), 10000)
            return
        if source.source_id in self._sources:
            self.statusBar().showMessage("Esa carpeta ya está en la biblioteca.", 5000)
            return
        watcher = LocalLibraryWatcher(self)
        watcher.rescan_requested.connect(
            lambda source_id=source.source_id: self._start_source_scan(source_id)
        )
        watcher.warning.connect(lambda message: self.statusBar().showMessage(message, 10000))
        self._watchers[source.source_id] = watcher
        self._add_source(source, source.root.name or str(source.root))

    def _add_source(
        self, source: JellyfinSource | LocalLibrarySource, display_name: str
    ) -> None:
        self._sources[source.source_id] = source
        self._source_names[source.source_id] = display_name
        self._update_source_label()
        self._start_source_scan(source.source_id)

    def _start_source_scan(self, source_id: str) -> None:
        source = self._sources.get(source_id)
        if source is None:
            return
        if source_id in self._scan_workers:
            self._pending_rescans.add(source_id)
            return
        worker = _SourceScanWorker(source)
        self._scan_workers[source_id] = worker
        worker.loaded.connect(self._on_source_loaded)
        worker.failed.connect(self._on_source_failed)
        worker.finished.connect(
            lambda current_source_id=source_id: self._on_scan_finished(
                current_source_id
            )
        )
        worker.start()

    def _on_source_loaded(
        self, source_id: str, snapshot: LibrarySnapshot, warnings: tuple[str, ...]
    ) -> None:
        if source_id not in self._sources:
            return
        self.catalog.replace_source(source_id, snapshot)
        source = self._sources.get(source_id)
        if isinstance(source, LocalLibrarySource):
            watcher = self._watchers.get(source_id)
            if watcher is not None:
                watcher.update_paths(source.watched_paths)
            if warnings:
                self.statusBar().showMessage(
                    f"Biblioteca escaneada con {len(warnings)} archivo(s) omitido(s): "
                    f"{warnings[0]}",
                    12000,
                )
        else:
            self.statusBar().showMessage(
                f"Biblioteca cargada: {len(snapshot.tracks)} canciones.",
                6000,
            )
        self._refresh_views()

    def _on_source_failed(self, source_id: str, message: str) -> None:
        if source_id not in self._sources:
            return
        self.statusBar().showMessage(
            f"No se pudo cargar {self._source_names.get(source_id, source_id)}: {message}",
            12000,
        )

    def _on_scan_finished(self, source_id: str) -> None:
        worker = self._scan_workers.pop(source_id, None)
        if worker is not None:
            worker.deleteLater()
        if source_id in self._pending_rescans:
            self._pending_rescans.discard(source_id)
            self._start_source_scan(source_id)

    def _update_source_label(self) -> None:
        self.source_list.clear()
        for source_id, name in self._source_names.items():
            source = self._sources[source_id]
            kind = "Jellyfin" if isinstance(source, JellyfinSource) else "Carpeta"
            row = QListWidgetItem(f"{kind} · {name}")
            row.setData(Qt.ItemDataRole.UserRole, source_id)
            self.source_list.addItem(row)
        has_sources = self.source_list.count() > 0
        self.source_list.setVisible(has_sources)
        self.source_empty_label.setVisible(not has_sources)

    def _remove_selected_source(self) -> None:
        row = self.source_list.currentItem()
        if row is None:
            self.statusBar().showMessage("Selecciona una fuente para quitarla.", 5000)
            return
        source_id = row.data(Qt.ItemDataRole.UserRole)
        if not isinstance(source_id, str):
            return
        self._sources.pop(source_id, None)
        self._source_names.pop(source_id, None)
        self.catalog.remove_source(source_id)
        self._pending_rescans.discard(source_id)
        watcher = self._watchers.pop(source_id, None)
        if watcher is not None:
            watcher.update_paths(())
            watcher.deleteLater()
        self._update_source_label()
        self._refresh_views()
        self.statusBar().showMessage("Fuente quitada de la biblioteca.", 5000)

    def _refresh_views(self) -> None:
        snapshot = self.catalog.snapshot()
        self.library_summary.setText(
            f"{len(snapshot.tracks)} canciones · {len(snapshot.albums)} álbumes · "
            f"{len(snapshot.artists)} artistas · {len(snapshot.playlists)} playlists"
        )
        self.artist_list.clear()
        for artist in sorted(snapshot.artists, key=lambda item: item.name.casefold()):
            row = QListWidgetItem(artist.name)
            row.setData(Qt.ItemDataRole.UserRole, artist)
            self.artist_list.addItem(row)
        self._set_empty_state(
            self.artist_list, self.artist_empty, "Aún no hay artistas."
        )

        self.album_list.clear()
        albums = sorted(snapshot.albums, key=lambda item: item.title.casefold())
        artist_names = {artist.id: artist.name for artist in snapshot.artists}
        for album in albums:
            names = ", ".join(
                artist_names.get(artist_id, "") for artist_id in album.artist_ids
            )
            row = QListWidgetItem(QIcon(), f"{album.title}\n{names}".strip())
            row.setData(Qt.ItemDataRole.UserRole, album)
            pixmap = self._album_pixmaps.get(album.id)
            if pixmap is None and album.artwork_uri:
                pixmap = QPixmap(album.artwork_uri)
            if pixmap is not None and not pixmap.isNull():
                row.setIcon(QIcon(pixmap))
            self.album_list.addItem(row)
        self._set_empty_state(
            self.album_list, self.album_empty, "Tus álbumes y portadas aparecerán aquí."
        )

        self._displayed_tracks = tuple(
            sorted(snapshot.tracks, key=lambda item: item.title.casefold())
        )
        self._populate_song_list(self._displayed_tracks)
        self.playlist_list.clear()
        for playlist in sorted(snapshot.playlists, key=lambda item: item.name.casefold()):
            row = QListWidgetItem(playlist.name)
            row.setData(Qt.ItemDataRole.UserRole, playlist)
            self.playlist_list.addItem(row)
        self._set_empty_state(
            self.playlist_list, self.playlist_empty, "No hay playlists disponibles."
        )
        if self._current_page == 2:
            self._artwork_timer.start()

    @staticmethod
    def _set_empty_state(
        listing: QListWidget, empty: QLabel, message: str
    ) -> None:
        has_items = listing.count() > 0
        empty.setText(message)
        empty.setVisible(not has_items)
        listing.setVisible(has_items)

    def _populate_song_list(self, tracks: tuple[Track, ...]) -> None:
        self.song_list.clear()
        snapshot = self.catalog.snapshot()
        artist_names = {artist.id: artist.name for artist in snapshot.artists}
        album_names = {album.id: album.title for album in snapshot.albums}
        for track in tracks:
            artist = ", ".join(
                artist_names.get(artist_id, "") for artist_id in track.artist_ids
            )
            album = album_names.get(track.album_id or "", "")
            details = " · ".join(value for value in (artist, album) if value)
            suffix = f"  —  {details}" if details else ""
            row = QListWidgetItem(f"{track.title}{suffix}")
            row.setData(Qt.ItemDataRole.UserRole, track)
            self.song_list.addItem(row)
        self._set_empty_state(self.song_list, self.song_empty, "No hay canciones.")

    def _schedule_search(self, _query: str) -> None:
        self._search_timer.start()

    def _apply_search(self) -> None:
        query = self.search_field.text().strip()
        if not query:
            if self._searching:
                self._searching = False
                self._current_page = 0
                self._highlight_navigation(0)
                self.page_title.setText("Inicio")
                self._page_stack.setCurrentIndex(0)
            self._refresh_views()
            return
        self._searching = True
        self.page_title.setText("Resultados")
        self._page_stack.setCurrentIndex(3)
        self._highlight_navigation(3)
        self._displayed_tracks = self.catalog.search(query)
        self._populate_song_list(self._displayed_tracks)

    def _request_album_artwork(self) -> None:
        viewport = self.album_list.viewport().rect()
        visible_albums: list[Album] = []
        for index in range(self.album_list.count()):
            row = self.album_list.item(index)
            if not self.album_list.visualItemRect(row).intersects(viewport):
                continue
            album = row.data(Qt.ItemDataRole.UserRole)
            if isinstance(album, Album):
                visible_albums.append(album)
        for album in visible_albums:
            if len(self._art_tasks) >= 4:
                break
            if not album.artwork_item_id or album.artwork_uri:
                continue
            key = (album.source_id, album.artwork_item_id)
            source = self._sources.get(album.source_id)
            if (
                not isinstance(source, JellyfinSource)
                or key in self._requested_art
                or key in self._loaded_art
                or key in self._failed_art
            ):
                continue
            self._requested_art.add(key)
            signals = _ArtworkSignals(self)
            task = _ArtworkTask(album.id, source, album.artwork_item_id, signals)
            signals.finished.connect(self._on_artwork_loaded)
            self._art_tasks.add(task)
            self._art_pool.start(task)

    def _on_artwork_loaded(
        self,
        album_id: str,
        source_id: str,
        item_id: str,
        image: bytes | None,
        error: str,
        task: _ArtworkTask,
    ) -> None:
        self._art_tasks.discard(task)
        key = (source_id, item_id)
        self._requested_art.discard(key)
        if error:
            self._failed_art.add(key)
            self.statusBar().showMessage(f"No se pudo cargar una portada: {error}", 7000)
            self._artwork_timer.start()
            return
        self._loaded_art.add(key)
        if not image:
            self._artwork_timer.start()
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(image):
            self._failed_art.add(key)
            self.statusBar().showMessage("Jellyfin devolvió una portada no válida.", 7000)
            self._artwork_timer.start()
            return
        self._album_pixmaps[album_id] = pixmap
        for index in range(self.album_list.count()):
            row = self.album_list.item(index)
            album = row.data(Qt.ItemDataRole.UserRole)
            if isinstance(album, Album) and album.id == album_id:
                row.setIcon(QIcon(pixmap))
                break
        self._update_current_cover()
        self._artwork_timer.start()

    def _play_artist(self, row: QListWidgetItem) -> None:
        artist = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(artist, Artist):
            self._play_tracks(self.catalog.tracks_for_artist(artist))

    def _play_album(self, row: QListWidgetItem) -> None:
        album = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(album, Album):
            self._play_tracks(self.catalog.tracks_for_album(album))

    def _play_song(self, row: QListWidgetItem) -> None:
        track = row.data(Qt.ItemDataRole.UserRole)
        if not isinstance(track, Track):
            return
        try:
            index = self._displayed_tracks.index(track)
        except ValueError:
            index = 0
            self._displayed_tracks = (track,)
        self.playback.play_queue(self._displayed_tracks, index)

    def _play_playlist(self, row: QListWidgetItem) -> None:
        playlist = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(playlist, Playlist):
            self._play_tracks(self.catalog.tracks_for_playlist(playlist))

    def _play_queued_item(self, row: QListWidgetItem) -> None:
        index = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(index, int):
            self.playback.play_index(index)

    def _play_tracks(self, tracks: tuple[Track, ...]) -> None:
        if tracks:
            self.playback.play_queue(tracks)

    def _download_for_playback(self, track: Track) -> None:
        source = self._sources.get(track.source_id)
        if not isinstance(source, JellyfinSource):
            self.playback.fail_track(track.id, "No se encuentra la fuente de audio.")
            return
        if track.id in self._download_workers:
            return
        worker = _MediaDownloadWorker(source, track)
        self._download_workers[track.id] = worker
        worker.downloaded.connect(self._on_media_downloaded)
        worker.failed.connect(self._on_media_download_failed)
        worker.finished.connect(
            lambda track_id=track.id: self._on_download_finished(track_id)
        )
        worker.start()
        self.statusBar().showMessage(f"Descargando {track.title} para reproducir…", 5000)

    def _on_media_downloaded(self, track_id: str, path: Path) -> None:
        self.playback.play_local_path(track_id, path)

    def _on_media_download_failed(self, track_id: str, message: str) -> None:
        self.playback.fail_track(track_id, message)

    def _on_download_finished(self, track_id: str) -> None:
        worker = self._download_workers.pop(track_id, None)
        if worker is not None:
            worker.deleteLater()

    def _on_current_track(self, track: Track | None) -> None:
        if track is None:
            self.track_title.setText("Nada en reproducción")
            self.track_artist.clear()
            self.cover_label.clear()
            return
        self.track_title.setText(track.title)
        snapshot = self.catalog.snapshot()
        artist_names = {artist.id: artist.name for artist in snapshot.artists}
        self.track_artist.setText(
            ", ".join(artist_names.get(item, "") for item in track.artist_ids)
        )
        self._update_current_cover()

    def _update_current_cover(self) -> None:
        track = self.playback.current_track
        pixmap: QPixmap | None = None
        if track is not None and track.artwork_uri:
            candidate = QPixmap(track.artwork_uri)
            if not candidate.isNull():
                pixmap = candidate
        if track is not None and pixmap is None and track.album_id:
            pixmap = self._album_pixmaps.get(track.album_id)
        if pixmap is None or pixmap.isNull():
            self.cover_label.clear()
            return
        self.cover_label.setPixmap(
            pixmap.scaled(
                self.cover_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _on_queue_changed(self, tracks: tuple[Track, ...]) -> None:
        self.queue_list.clear()
        for index, track in enumerate(tracks):
            row = QListWidgetItem(track.title)
            row.setData(Qt.ItemDataRole.UserRole, index)
            self.queue_list.addItem(row)

    def _on_position(self, position: int) -> None:
        if not self.progress.isSliderDown():
            self.progress.setValue(position)
        self.current_time.setText(self._format_time(position // 1000))

    def _on_duration(self, duration: int) -> None:
        self.progress.setRange(0, max(0, duration))
        self.total_time.setText(self._format_time(duration // 1000))

    def _on_playback_state(self, state: object) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            icon = QStyle.StandardPixmap.SP_MediaPause
            name = "Pausar"
        else:
            icon = QStyle.StandardPixmap.SP_MediaPlay
            name = "Reproducir"
        self.play_button.setIcon(self.style().standardIcon(icon))
        self.play_button.setAccessibleName(name)

    def _cache_directory(self) -> Path:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.CacheLocation
        )
        return Path(location) if location else Path.home() / ".cache" / "ituna"

    @staticmethod
    def _format_time(seconds: int) -> str:
        minutes, remainder = divmod(max(0, seconds), 60)
        return f"{minutes}:{remainder:02d}"

    def closeEvent(self, event) -> None:
        self.playback.player.stop()
        active_workers = list(self._scan_workers.values()) + list(
            self._download_workers.values()
        )
        for worker in active_workers:
            worker.wait()
        self._art_pool.waitForDone(10000)
        super().closeEvent(event)

