from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path
import re
import shutil
import threading
import tempfile

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QRunnable,
    QSettings,
    QStandardPaths,
    QSize,
    Qt,
    QUrl,
    QThread,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QImageReader, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStackedWidget,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ituna.application.library import LibraryCatalog
from ituna.application.local_watch import LocalLibraryWatcher
from ituna.application.sync import (
    PlaylistSyncState,
    SyncPlanner,
    SyncPlan,
    SyncTarget,
    VirtualSyncTarget,
)
from ituna.application.sync_state import SyncStateStore, SyncStateStoreError
from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.models import DeviceDiscoverySnapshot
from ituna.devices.ports import DeviceAdapterError
from ituna.devices.services.factory import create_linux_device_discovery
from ituna.devices.services.udev_monitor import UdevEventMonitor
from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track
from ituna.media.player import PlaybackController
from ituna.media.streaming import JellyfinStreamProxy, PlaybackStreamCache
from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import JellyfinClient, JellyfinError
from ituna.sources.local.scanner import LocalLibrarySource, LocalScanError
from ituna.ui.connect_dialog import ConnectDialog
from ituna.ui.device_page import DevicePage
from ituna.ui.library_models import (
    AlbumGridView,
    ArtistGridView,
    PlaylistGridView,
    TrackTableModel,
    TrackTableView,
)
from ituna.ui.playback_bar import PlaybackBar
from ituna.ui.sidebar import LibrarySidebar
from ituna.ui.sync_review_page import SyncReviewPage
from ituna.ui.theme import apply_ituna_theme
from ituna.storage.favorites import FavoritesStore, FavoritesStoreError
from ituna.storage.downloads import DownloadsStore, DownloadsStoreError
from ituna.storage.playlists import PlaylistStore, PlaylistStoreError


class _SourceScanWorker(QThread):
    loaded = Signal(str, object, object)
    failed = Signal(str, str)

    def __init__(self, source: JellyfinSource | LocalLibrarySource) -> None:
        super().__init__()
        self.source = source

    def run(self) -> None:
        try:
            snapshot = self.source.scan(cancelled=self.isInterruptionRequested)
        except CancelledError:
            return
        except (JellyfinError, LocalScanError, OSError, ValueError) as error:
            self.failed.emit(self.source.source_id, str(error))
            return
        if self.isInterruptionRequested():
            return
        warnings = getattr(self.source, "scan_warnings", ())
        self.loaded.emit(self.source.source_id, snapshot, warnings)


class _PermanentDownloadWorker(QThread):
    downloaded = Signal(str, object)
    failed = Signal(str, str)
    cancelled = Signal(str)
    progress = Signal(str, int)

    def __init__(
        self, source: JellyfinSource, track: Track, destination: Path
    ) -> None:
        super().__init__()
        self.source = source
        self.track = track
        self.destination = destination

    def run(self) -> None:
        try:
            self.source.download_track(
                self.track,
                self.destination,
                cancelled=self.isInterruptionRequested,
                progress=self._report_progress,
            )
        except CancelledError:
            self.cancelled.emit(self.track.id)
            return
        except (JellyfinError, OSError, ValueError) as error:
            self.failed.emit(self.track.id, self._explain_error(error))
            return
        if self.isInterruptionRequested():
            self.cancelled.emit(self.track.id)
            return
        self.downloaded.emit(self.track.id, self.destination)

    def _report_progress(self, received: int, total: int | None) -> None:
        percent = int(received * 100 / total) if total and total > 0 else -1
        self.progress.emit(self.track.id, min(100, percent))

    @staticmethod
    def _explain_error(error: Exception) -> str:
        if isinstance(error, JellyfinError):
            status = error.status_code
            if error.kind == "auth" or status == 401:
                return (
                    "Autenticación: Jellyfin rechazó la sesión (HTTP 401). "
                    "Vuelve a conectar la fuente."
                )
            if error.kind == "proxy" or (status == 403 and error.response_source):
                return (
                    f"Bloqueo del proxy/WAF (HTTP 403): {error}. Ituna no "
                    "intentará eludirlo; revisa la ruta pública y la política "
                    "del proxy."
                )
            if error.kind == "permission" or status == 403:
                return (
                    "Permisos: Jellyfin denegó esta descarga (HTTP 403). "
                    "Comprueba los permisos del usuario en el servidor."
                )
            if error.kind == "storage":
                return (
                    "No se pudo escribir el archivo en el destino. Comprueba el "
                    "espacio disponible y los permisos de la carpeta."
                )
            if error.kind == "network":
                return (
                    "Error de red: no se pudo completar la descarga desde Jellyfin. "
                    "Comprueba la conexión e inténtalo de nuevo."
                )
            if status == 404:
                return "Jellyfin no encuentra el archivo solicitado (HTTP 404)."
            if status is not None and status >= 500:
                return f"Error del servidor Jellyfin (HTTP {status}): {error}"
            if status is not None:
                return f"Error de descarga Jellyfin (HTTP {status}): {error}"
            return f"Error de red o de respuesta de Jellyfin: {error}"
        if isinstance(error, OSError):
            return (
                "No se pudo escribir el archivo en el destino. Comprueba el "
                "espacio disponible y los permisos de la carpeta."
            )
        return f"No se pudo guardar el archivo: {error}"


class _TrackExportWorker(QThread):
    copied = Signal(str, str)
    failed = Signal(str, str)
    cancelled = Signal(str)

    def __init__(self, track_id: str, source: Path, destination: Path) -> None:
        super().__init__()
        self.track_id = track_id
        self.source = source
        self.destination = destination

    def run(self) -> None:
        temporary: Path | None = None
        try:
            if self.source.resolve() == self.destination.resolve():
                raise ValueError("El destino coincide con el archivo de origen.")
            self.destination.parent.mkdir(parents=True, exist_ok=True)
            with self.source.open("rb") as source:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=self.destination.parent,
                    prefix=f".{self.destination.name}.",
                    suffix=".ituna-part",
                    delete=False,
                ) as output:
                    temporary = Path(output.name)
                    while chunk := source.read(256 * 1024):
                        if self.isInterruptionRequested():
                            raise CancelledError()
                        output.write(chunk)
            shutil.copystat(self.source, temporary)
            temporary.replace(self.destination)
        except CancelledError:
            self.cancelled.emit(self.track_id)
        except (OSError, ValueError) as error:
            self.failed.emit(self.track_id, str(error))
        else:
            self.copied.emit(self.track_id, str(self.destination))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


class _DeviceDiscoveryWorker(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, service: DeviceDiscoveryService) -> None:
        super().__init__()
        self.service = service

    def run(self) -> None:
        if self.isInterruptionRequested():
            return
        try:
            snapshot = self.service.discover(
                cancelled=self.isInterruptionRequested
            )
        except CancelledError:
            return
        except (DeviceAdapterError, OSError, TimeoutError, ValueError) as error:
            self.failed.emit(str(error))
            return
        if self.isInterruptionRequested():
            return
        self.loaded.emit(snapshot)


class _ArtworkSignals(QObject):
    finished = Signal(str, str, str, object, str, object)


class _ArtworkTask(QRunnable):
    def __init__(
        self,
        album_id: str,
        source_id: str,
        item_id: str,
        loader: Callable[[], bytes | Path | None],
        *,
        local_file: bool,
        signals: _ArtworkSignals,
    ) -> None:
        super().__init__()
        self.album_id = album_id
        self.source_id = source_id
        self.item_id = item_id
        self.loader = loader
        self.local_file = local_file
        self.signals = signals
        self._cancelled = threading.Event()
        self.setAutoDelete(False)

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self) -> None:
        if self._cancelled.is_set():
            self._emit_cancelled()
            return
        try:
            resource = self.loader()
            if self._cancelled.is_set():
                self._emit_cancelled()
                return
            image, error_message = self._decode(resource)
        except (JellyfinError, OSError, ValueError) as error:
            message = (
                "No se pudo leer la portada local."
                if self.local_file and isinstance(error, OSError)
                else str(error)
            )
            self.signals.finished.emit(
                self.album_id,
                self.source_id,
                self.item_id,
                None,
                message,
                self,
            )
            return
        if self._cancelled.is_set():
            self._emit_cancelled()
            return
        self.signals.finished.emit(
            self.album_id,
            self.source_id,
            self.item_id,
            image,
            error_message or "",
            self,
        )

    def _emit_cancelled(self) -> None:
        self.signals.finished.emit(
            self.album_id,
            self.source_id,
            self.item_id,
            None,
            "",
            self,
        )

    @staticmethod
    def _decode(
        resource: bytes | Path | None,
    ) -> tuple[QImage | None, str | None]:
        if resource is None:
            return None, None
        buffer: QBuffer | None = None
        if isinstance(resource, Path):
            reader = QImageReader(str(resource))
        else:
            buffer = QBuffer()
            buffer.setData(QByteArray(resource))
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                return None, "No se pudo leer la portada."
            reader = QImageReader(buffer)
        reader.setAutoTransform(True)
        source_size = reader.size()
        if source_size.isValid():
            reader.setScaledSize(
                source_size.scaled(
                    QSize(512, 512), Qt.AspectRatioMode.KeepAspectRatio
                )
            )
        image = reader.read()
        if image.isNull():
            return None, "La portada no es una imagen válida."
        return image, None


class MainWindow(QMainWindow):
    def __init__(
        self,
        device_service: DeviceDiscoveryService | None = None,
        device_monitor: UdevEventMonitor | None = None,
        favorites_store: FavoritesStore | None = None,
        downloads_store: DownloadsStore | None = None,
        playlist_store: PlaylistStore | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("Ituna")
        app_icon = QIcon(str(Path(__file__).parent / "assets" / "ituna.svg"))
        self.setWindowIcon(app_icon)
        application = QApplication.instance()
        if application is not None:
            application.setWindowIcon(app_icon)
        self.resize(1240, 800)
        self.setMinimumSize(900, 600)
        self.catalog = LibraryCatalog()
        self._favorites_store = favorites_store or FavoritesStore(
            self._favorites_path()
        )
        self._favorites_error: str | None = None
        try:
            self._favorite_ids = set(self._favorites_store.load())
        except FavoritesStoreError as error:
            self._favorite_ids = set()
            self._favorites_error = str(error)
        self._downloads_store = downloads_store or DownloadsStore(
            self._downloads_path()
        )
        self._download_error: str | None = None
        try:
            self._download_paths = self._downloads_store.load()
        except DownloadsStoreError as error:
            self._download_paths = {}
            self._download_error = str(error)
        self._playlist_store = playlist_store or PlaylistStore(
            self._config_directory() / "playlists.json"
        )
        self._playlist_error: str | None = None
        try:
            self._local_playlists = list(self._playlist_store.load())
        except PlaylistStoreError as error:
            self._local_playlists = []
            self._playlist_error = str(error)
        self._sync_state_store = SyncStateStore(
            self._config_directory() / "sync.json"
        )
        try:
            self._sync_associations = list(
                self._sync_state_store.load_associations()
            )
            self._sync_history = list(self._sync_state_store.load_history())
        except SyncStateStoreError as error:
            self._sync_associations = []
            self._sync_history = []
            self.statusBar().showMessage(str(error), 10000)
        self._virtual_targets: dict[str, VirtualSyncTarget] = {}
        self._sync_plan: SyncPlan | None = None
        self._settings = QSettings("Ituna", "Ituna")
        self._cache_settings_error: str | None = None
        try:
            self._cache_limit_mib = int(
                self._settings.value("playback/cache-limit-mib", 512)
            )
        except (TypeError, ValueError):
            self._cache_limit_mib = 512
            self._cache_settings_error = (
                "El límite de caché guardado no es válido; se usará 512 MiB."
            )
        self._cache_limit_mib = max(0, min(8192, self._cache_limit_mib))
        self._playback_cache = PlaybackStreamCache(
            self._cache_limit_mib * 1024 * 1024
        )
        self._playback_cache.register_directory(self._cache_directory() / "audio")
        self._stream_proxy = JellyfinStreamProxy(self._playback_cache, self)
        self._sources: dict[str, JellyfinSource | LocalLibrarySource] = {}
        self._source_names: dict[str, str] = {}
        self._watchers: dict[str, LocalLibraryWatcher] = {}
        self._scan_workers: dict[str, _SourceScanWorker] = {}
        self._pending_rescans: set[str] = set()
        self._download_workers: dict[str, _PermanentDownloadWorker] = {}
        self._export_workers: dict[str, _TrackExportWorker] = {}
        self._permanent_download_ids: set[str] = set()
        self._device_service = device_service or create_linux_device_discovery()
        self._device_monitor = device_monitor or UdevEventMonitor(self)
        self._device_worker: _DeviceDiscoveryWorker | None = None
        self._device_refresh_pending = False
        self._art_tasks: set[_ArtworkTask] = set()
        self._requested_art: set[tuple[str, str]] = set()
        self._loaded_art: set[tuple[str, str]] = set()
        self._failed_art: set[tuple[str, str]] = set()
        self._album_pixmaps: dict[str, QPixmap] = {}
        self._displayed_tracks: tuple[Track, ...] = ()
        self._current_page = 0
        self._navigation_history = [0]
        self._history_cursor = 0
        self._selected_source_id: str | None = None
        self._updating_source_selector = False
        self._searching = False
        self._closing = False
        self._close_ready = False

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
        self._shutdown_timer = QTimer(self)
        self._shutdown_timer.setInterval(25)
        self._shutdown_timer.timeout.connect(self._finish_shutdown)

        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        sidebar = self._build_sidebar()
        content = self._build_content()
        toolbar = self._build_topbar()
        player_bar = self._build_player_bar()
        workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.setChildrenCollapsible(False)
        workspace.addWidget(sidebar)
        workspace.addWidget(content)
        workspace.setStretchFactor(0, 0)
        workspace.setStretchFactor(1, 1)
        workspace.setSizes([224, 1016])
        self._workspace_splitter = workspace
        root_layout.addWidget(toolbar)
        root_layout.addWidget(player_bar)
        root_layout.addWidget(workspace, 1)
        self.setCentralWidget(root)
        apply_ituna_theme(self)
        self._build_download_status()
        self._connect_playback()
        self._stream_proxy.stream_failed.connect(self._on_stream_failure)
        self.device_page.refresh_requested.connect(self._refresh_devices)
        self._device_monitor.devices_changed.connect(self._refresh_devices)
        self._device_monitor.status_changed.connect(
            self.device_page.set_monitor_status
        )
        self._device_monitor.start()
        self._select_page(0)
        self._refresh_views()
        if self._favorites_error:
            self.statusBar().showMessage(self._favorites_error, 12000)
        if self._download_error:
            self.statusBar().showMessage(self._download_error, 12000)
        if self._cache_settings_error:
            self.statusBar().showMessage(self._cache_settings_error, 12000)
        QTimer.singleShot(0, self._refresh_devices)

    def _build_sidebar(self) -> QWidget:
        sidebar = LibrarySidebar(self)
        sidebar.brand_icon.setPixmap(self.windowIcon().pixmap(QSize(34, 34)))
        sidebar.brand_icon.setAccessibleName("Icono de Ituna: atún estilizado")
        self.sidebar = sidebar
        self._page_names = sidebar.page_names
        self._navigation = list(sidebar.navigation_buttons)
        self.source_empty_label = sidebar.source_empty_label
        self.source_list = sidebar.source_list
        sidebar.page_requested.connect(self._select_page)
        sidebar.add_folder_requested.connect(self._add_local_folder)
        sidebar.remove_source_requested.connect(self._remove_selected_source)
        sidebar.connect_jellyfin_requested.connect(self._connect_jellyfin)
        return sidebar

    def _build_topbar(self) -> QWidget:
        toolbar = QWidget()
        toolbar.setObjectName("topToolbar")
        layout = QHBoxLayout(toolbar)
        layout.setContentsMargins(14, 8, 16, 8)
        layout.setSpacing(8)
        self.sidebar_toggle = QToolButton()
        self.sidebar_toggle.setObjectName("sidebarToggle")
        self.sidebar_toggle.setIcon(
            QApplication.style().standardIcon(
                QStyle.StandardPixmap.SP_TitleBarShadeButton
            )
        )
        self.sidebar_toggle.setAccessibleName("Contraer barra lateral")
        self.sidebar_toggle.setToolTip("Contraer barra lateral")
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        layout.addWidget(self.sidebar_toggle)
        self.back_button = self._player_button(
            QStyle.StandardPixmap.SP_ArrowBack, "Atrás"
        )
        self.back_button.clicked.connect(self._navigate_back)
        self.forward_button = self._player_button(
            QStyle.StandardPixmap.SP_ArrowForward, "Adelante"
        )
        self.forward_button.clicked.connect(self._navigate_forward)
        layout.addWidget(self.back_button)
        layout.addWidget(self.forward_button)
        self.page_title = QLabel("Inicio")
        self.page_title.setStyleSheet("font-size: 17px; font-weight: 650;")
        layout.addWidget(self.page_title)
        layout.addStretch(1)
        self.source_selector = QComboBox()
        self.source_selector.setAccessibleName("Filtrar por fuente musical")
        self.source_selector.addItem("Todas las fuentes", None)
        self.source_selector.setMinimumWidth(150)
        self.source_selector.currentIndexChanged.connect(
            self._on_source_filter_changed
        )
        layout.addWidget(self.source_selector)
        self.download_selected_button = QPushButton("Guardar en…")
        self.download_selected_button.setEnabled(False)
        self.download_selected_button.setToolTip(
            "Selecciona una canción para ver las acciones disponibles."
        )
        self.download_selected_button.clicked.connect(self._download_selected_track)
        layout.addWidget(self.download_selected_button)
        self.cache_button = QPushButton()
        self.cache_button.clicked.connect(self._configure_playback_cache)
        layout.addWidget(self.cache_button)
        self._update_cache_button()
        self.search_field = QLineEdit()
        self.search_field.setPlaceholderText("Buscar artistas, álbumes y canciones")
        self.search_field.setClearButtonEnabled(True)
        self.search_field.setMaximumWidth(320)
        self.search_field.textChanged.connect(self._schedule_search)
        layout.addWidget(self.search_field)
        return toolbar

    def _toggle_sidebar(self) -> None:
        self.sidebar.toggle_collapsed()
        collapsed = self.sidebar.is_collapsed
        self.sidebar_toggle.setIcon(
            QApplication.style().standardIcon(
                QStyle.StandardPixmap.SP_TitleBarUnshadeButton
                if collapsed
                else QStyle.StandardPixmap.SP_TitleBarShadeButton
            )
        )
        label = "Expandir" if collapsed else "Contraer"
        self.sidebar_toggle.setAccessibleName(f"{label} barra lateral")
        self.sidebar_toggle.setToolTip(f"{label} barra lateral")
        total_width = max(1, self._workspace_splitter.width())
        sidebar_width = 68 if collapsed else 232
        self._workspace_splitter.setSizes(
            [sidebar_width, max(1, total_width - sidebar_width)]
        )

    def _build_download_status(self) -> None:
        self.download_progress = QProgressBar(self)
        self.download_progress.setObjectName("downloadProgress")
        self.download_progress.setFixedWidth(150)
        self.download_progress.setTextVisible(False)
        self.download_progress.setRange(0, 100)
        self.download_cancel_button = QPushButton("Cancelar", self)
        self.download_cancel_button.setObjectName("downloadCancel")
        self.download_cancel_button.clicked.connect(self._cancel_download)
        self.statusBar().addPermanentWidget(self.download_progress)
        self.statusBar().addPermanentWidget(self.download_cancel_button)
        self.download_progress.hide()
        self.download_cancel_button.hide()

    def _cancel_download(self) -> None:
        for worker in self._download_workers.values():
            if worker.isRunning():
                worker.requestInterruption()
        self.download_cancel_button.setEnabled(False)
        self.download_cancel_button.setText("Cancelando…")
        self.statusBar().showMessage(
            "Cancelando la descarga; el archivo parcial se descartará.", 8000
        )

    def _on_download_progress(self, track_id: str, percent: int) -> None:
        if self._closing or track_id not in self._download_workers:
            return
        if percent < 0:
            self.download_progress.setRange(0, 0)
        else:
            self.download_progress.setRange(0, 100)
            self.download_progress.setValue(percent)

    def _finish_download_status(self) -> None:
        if self._download_workers:
            return
        self.download_progress.hide()
        self.download_cancel_button.hide()
        self.download_cancel_button.setEnabled(True)
        self.download_cancel_button.setText("Cancelar")

    def _configure_playback_cache(self) -> None:
        value, accepted = QInputDialog.getInt(
            self,
            "Caché temporal de reproducción",
            "Límite de caché (MiB; 0 desactiva la caché en disco):",
            self._cache_limit_mib,
            0,
            8192,
            128,
        )
        if not accepted:
            return
        self._cache_limit_mib = value
        self._playback_cache.set_limit(value * 1024 * 1024)
        self._settings.setValue("playback/cache-limit-mib", value)
        self._update_cache_button()
        self.statusBar().showMessage(
            "Caché temporal desactivada."
            if value == 0
            else f"Límite de caché temporal: {value} MiB.",
            5000,
        )

    def _update_cache_button(self) -> None:
        label = "desactivada" if self._cache_limit_mib == 0 else f"{self._cache_limit_mib} MiB"
        self.cache_button.setText(f"Caché: {label}")
        self.cache_button.setAccessibleName(
            f"Configurar caché temporal de reproducción: {label}"
        )
        self.cache_button.setToolTip(
            "Limita o desactiva los archivos temporales usados para reproducir Jellyfin."
        )

    def _navigate_back(self) -> None:
        if self._history_cursor <= 0:
            return
        self._history_cursor -= 1
        self._select_page(
            self._navigation_history[self._history_cursor], record_history=False
        )

    def _navigate_forward(self) -> None:
        if self._history_cursor + 1 >= len(self._navigation_history):
            return
        self._history_cursor += 1
        self._select_page(
            self._navigation_history[self._history_cursor], record_history=False
        )

    def _update_history_buttons(self) -> None:
        self.back_button.setEnabled(self._history_cursor > 0)
        self.forward_button.setEnabled(
            self._history_cursor + 1 < len(self._navigation_history)
        )

    def _on_source_filter_changed(self, _index: int) -> None:
        if self._updating_source_selector:
            return
        selected = self.source_selector.currentData()
        self._selected_source_id = selected if isinstance(selected, str) else None
        self._refresh_views()

    def _build_content(self) -> QWidget:
        content = QWidget()
        content.setObjectName("libraryContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 18, 16)
        layout.setSpacing(12)

        self._page_stack = QStackedWidget()
        self._page_stack.addWidget(self._build_home_page())
        artist_browser, self.artist_list, self.artist_empty = self._build_list_page(
            "Aún no hay artistas. Añade una carpeta o conecta Jellyfin.",
            grid="artists",
        )
        (
            self._artist_page,
            self.artist_detail_title,
            self.artist_detail_subtitle,
            _,
            self.artist_tracks_table,
            self.artist_tracks_model,
            self.artist_detail_empty,
            self.artist_play_button,
        ) = self._build_inspector_page(
            artist_browser,
            "Selecciona un artista",
            "Sus canciones aparecerán aquí.",
        )
        album_browser, self.album_list, self.album_empty = self._build_list_page(
            "Tus álbumes y sus portadas aparecerán aquí.",
            grid="albums",
        )
        self.album_list.verticalScrollBar().valueChanged.connect(
            lambda _value: self._artwork_timer.start()
        )
        (
            self._album_page,
            self.album_detail_title,
            self.album_detail_subtitle,
            self.album_detail_cover,
            self.album_tracks_table,
            self.album_tracks_model,
            self.album_detail_empty,
            self.album_play_button,
        ) = self._build_inspector_page(
            album_browser,
            "Selecciona un álbum",
            "Elige un álbum para consultar su contenido.",
            show_artwork=True,
        )
        (
            self._song_page,
            self.song_list,
            self.song_model,
            self.song_empty,
            self.song_play_button,
            self.song_favorite_button,
        ) = self._build_track_collection_page(
            "Canciones",
            "No hay canciones en la biblioteca.",
            action_label="Añadir a favoritos",
        )
        (
            self._favorites_page,
            self.favorites_table,
            self.favorites_model,
            self.favorites_empty,
            self.favorites_play_button,
            self.favorites_remove_button,
        ) = self._build_track_collection_page(
            "Favoritos",
            "Aún no has marcado canciones como favoritas.",
            action_label="Quitar de favoritos",
        )
        (
            self._downloads_page,
            self.downloads_table,
            self.downloads_model,
            self.downloads_empty,
            self.downloads_play_button,
            _,
        ) = self._build_track_collection_page(
            "Descargas",
            "Las descargas permanentes solicitadas aparecerán aquí. "
            "La caché de reproducción es temporal y no se muestra en esta lista.",
        )
        playlist_browser, self.playlist_list, self.playlist_empty = self._build_list_page(
            "No hay playlists disponibles.",
            grid="playlists",
        )
        playlist_toolbar = QHBoxLayout()
        self.playlist_search_field = QLineEdit()
        self.playlist_search_field.setPlaceholderText("Buscar playlists")
        self.playlist_search_field.setClearButtonEnabled(True)
        self.playlist_sort_selector = QComboBox()
        self.playlist_sort_selector.addItems(("Nombre", "Número de canciones"))
        self.playlist_create_button = QPushButton("Crear")
        self.playlist_rename_button = QPushButton("Renombrar")
        self.playlist_duplicate_button = QPushButton("Duplicar")
        self.playlist_delete_button = QPushButton("Eliminar")
        self.playlist_import_button = QPushButton("Importar")
        self.playlist_export_button = QPushButton("Exportar")
        self.playlist_sync_button = QPushButton("Sincronizar")
        for button in (
            self.playlist_rename_button,
            self.playlist_duplicate_button,
            self.playlist_delete_button,
            self.playlist_export_button,
            self.playlist_sync_button,
        ):
            button.setEnabled(False)
        playlist_toolbar.addWidget(self.playlist_create_button)
        playlist_toolbar.addWidget(self.playlist_rename_button)
        playlist_toolbar.addWidget(self.playlist_duplicate_button)
        playlist_toolbar.addWidget(self.playlist_delete_button)
        playlist_toolbar.addWidget(self.playlist_import_button)
        playlist_toolbar.addWidget(self.playlist_export_button)
        playlist_toolbar.addWidget(self.playlist_sync_button)
        playlist_toolbar.addWidget(self.playlist_search_field)
        playlist_toolbar.addWidget(self.playlist_sort_selector)
        playlist_toolbar.addStretch(1)
        playlist_browser.layout().insertLayout(0, playlist_toolbar)
        (
            self._playlist_page,
            self.playlist_detail_title,
            self.playlist_detail_subtitle,
            _,
            self.playlist_tracks_table,
            self.playlist_tracks_model,
            self.playlist_detail_empty,
            self.playlist_play_button,
        ) = self._build_inspector_page(
            playlist_browser,
            "Selecciona una playlist",
            "Sus canciones aparecerán aquí.",
        )
        playlist_detail_layout = self._playlist_page.widget(1).layout()
        playlist_detail_actions = QHBoxLayout()
        self.playlist_queue_button = QPushButton("Añadir a la cola")
        self.playlist_queue_button.setEnabled(False)
        self.playlist_remove_track_button = QPushButton("Quitar canción")
        self.playlist_remove_track_button.setEnabled(False)
        self.playlist_move_up_button = QPushButton("Subir")
        self.playlist_move_up_button.setEnabled(False)
        self.playlist_move_down_button = QPushButton("Bajar")
        self.playlist_move_down_button.setEnabled(False)
        self.playlist_detail_sync_button = QPushButton("Sincronizar")
        self.playlist_detail_sync_button.setEnabled(False)
        playlist_detail_actions.addWidget(self.playlist_queue_button)
        playlist_detail_actions.addWidget(self.playlist_remove_track_button)
        playlist_detail_actions.addWidget(self.playlist_move_up_button)
        playlist_detail_actions.addWidget(self.playlist_move_down_button)
        playlist_detail_actions.addWidget(self.playlist_detail_sync_button)
        playlist_detail_actions.addStretch(1)
        playlist_detail_layout.insertLayout(3, playlist_detail_actions)
        self.device_page = DevicePage()
        self.sync_review_page = SyncReviewPage()
        self.sync_review_page.prepare_requested.connect(
            self._prepare_sync_plan
        )
        self.sync_review_page.execute_requested.connect(
            self._execute_sync_plan
        )
        self.sync_review_page.virtual_requested.connect(
            self._create_virtual_sync_target
        )
        for page in (
            self._artist_page,
            self._album_page,
            self._song_page,
            self._playlist_page,
            self._favorites_page,
            self._downloads_page,
            self.device_page,
            self.sync_review_page,
        ):
            self._page_stack.addWidget(page)
        self._content_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._content_splitter.setChildrenCollapsible(False)
        self._content_splitter.addWidget(self._page_stack)
        self._content_splitter.addWidget(self._build_queue_panel())
        self._content_splitter.setStretchFactor(0, 1)
        self._content_splitter.setStretchFactor(1, 0)
        self._content_splitter.setSizes([850, 250])
        layout.addWidget(self._content_splitter, 1)

        self.artist_list.itemDoubleClicked.connect(self._play_artist)
        self.artist_list.currentItemChanged.connect(self._on_artist_selected)
        self.artist_play_button.clicked.connect(self._play_selected_artist)
        self.album_list.itemDoubleClicked.connect(self._play_album)
        self.album_list.currentItemChanged.connect(self._on_album_selected)
        self.album_play_button.clicked.connect(self._play_selected_album)
        self.album_tracks_table.doubleClicked.connect(
            lambda index: self._play_table_track(self.album_tracks_model, index)
        )
        self.song_list.doubleClicked.connect(self._play_song)
        self.song_play_button.clicked.connect(self._play_selected_song)
        self.song_favorite_button.clicked.connect(
            self._toggle_selected_song_favorite
        )
        self.song_list.selectionModel().selectionChanged.connect(
            self._update_favorite_action
        )
        self.playlist_list.itemDoubleClicked.connect(self._play_playlist)
        self.playlist_list.currentItemChanged.connect(self._on_playlist_selected)
        self.playlist_play_button.clicked.connect(self._play_selected_playlist)
        self.playlist_create_button.clicked.connect(self._create_playlist)
        self.playlist_rename_button.clicked.connect(self._rename_selected_playlist)
        self.playlist_duplicate_button.clicked.connect(self._duplicate_selected_playlist)
        self.playlist_delete_button.clicked.connect(self._delete_selected_playlist)
        self.playlist_import_button.clicked.connect(self._import_playlist)
        self.playlist_export_button.clicked.connect(self._export_selected_playlist)
        self.playlist_sync_button.clicked.connect(self._sync_selected_playlist)
        self.playlist_queue_button.clicked.connect(self._queue_selected_playlist)
        self.playlist_remove_track_button.clicked.connect(
            self._remove_selected_track_from_playlist
        )
        self.playlist_move_up_button.clicked.connect(
            lambda: self._move_playlist_track(-1)
        )
        self.playlist_move_down_button.clicked.connect(
            lambda: self._move_playlist_track(1)
        )
        self.playlist_detail_sync_button.clicked.connect(self._sync_selected_playlist)
        self.playlist_search_field.textChanged.connect(self._refresh_views)
        self.playlist_sort_selector.currentTextChanged.connect(
            lambda _text: self._refresh_views()
        )
        self.playlist_tracks_table.doubleClicked.connect(
            lambda index: self._play_table_track(
                self.playlist_tracks_model, index
            )
        )
        self.playlist_tracks_table.selectionModel().selectionChanged.connect(
            lambda *_args: self._update_playlist_action_states(
                self._selected_playlist()
            )
        )
        self.artist_tracks_table.doubleClicked.connect(
            lambda index: self._play_table_track(self.artist_tracks_model, index)
        )
        self.favorites_table.doubleClicked.connect(self._play_favorite)
        self.favorites_play_button.clicked.connect(self._play_selected_favorite)
        self.favorites_remove_button.clicked.connect(
            self._remove_selected_favorite
        )
        self.favorites_table.selectionModel().selectionChanged.connect(
            self._update_favorite_action
        )
        self.downloads_table.selectionModel().selectionChanged.connect(
            self._update_favorite_action
        )
        self.song_list.selectionModel().selectionChanged.connect(
            lambda *_args: self._update_download_button()
        )
        self.favorites_table.selectionModel().selectionChanged.connect(
            lambda *_args: self._update_download_button()
        )
        self.downloads_table.selectionModel().selectionChanged.connect(
            lambda *_args: self._update_download_button()
        )
        for table in (
            self.artist_tracks_table,
            self.album_tracks_table,
            self.playlist_tracks_table,
        ):
            table.selectionModel().selectionChanged.connect(
                lambda *_args: self._update_download_button()
            )
        for table in (
            self.artist_tracks_table,
            self.album_tracks_table,
            self.playlist_tracks_table,
            self.song_list,
            self.favorites_table,
            self.downloads_table,
        ):
            table.customContextMenuRequested.connect(
                lambda position, current_table=table:
                self._show_track_context_menu(current_table, position)
            )
        self.downloads_table.doubleClicked.connect(self._play_download)
        self.downloads_play_button.clicked.connect(self._play_selected_download)
        self._update_download_button()
        return content

    def _build_track_collection_page(
        self, title: str, empty_text: str, *, action_label: str | None = None
    ) -> tuple[
        QWidget,
        TrackTableView,
        TrackTableModel,
        QLabel,
        QPushButton,
        QPushButton | None,
    ]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        heading = QLabel(title)
        heading.setStyleSheet("font-size: 15px; font-weight: 600;")
        play = QPushButton("Reproducir seleccionada")
        play.setEnabled(False)
        action = QPushButton(action_label) if action_label else None
        toolbar.addWidget(heading)
        toolbar.addStretch(1)
        if action is not None:
            action.setEnabled(False)
            toolbar.addWidget(action)
        toolbar.addWidget(play)
        layout.addLayout(toolbar)
        empty = QLabel(empty_text)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        table = TrackTableView()
        model = TrackTableModel(table)
        table.setModel(model)
        table.selectionModel().selectionChanged.connect(
            lambda *_args, current_table=table: self._update_track_actions(
                current_table
            )
        )
        layout.addWidget(empty, 1)
        layout.addWidget(table, 1)
        table.hide()
        return page, table, model, empty, play, action

    def _build_inspector_page(
        self,
        browser: QWidget,
        title: str,
        subtitle: str,
        *,
        show_artwork: bool = False,
    ) -> tuple[
        QStackedWidget,
        QLabel,
        QLabel,
        QLabel | None,
        TrackTableView,
        TrackTableModel,
        QLabel,
        QPushButton,
    ]:
        page = QStackedWidget()
        page.setObjectName("collectionDetailStack")
        page.addWidget(browser)
        detail = QWidget()
        detail.setObjectName("collectionDetail")
        layout = QVBoxLayout(detail)
        layout.setContentsMargins(18, 12, 18, 18)
        layout.setSpacing(14)
        back = QPushButton("‹  Volver")
        back.setObjectName("detailBackButton")
        back.setFixedWidth(112)

        def return_to_browser() -> None:
            page.setCurrentIndex(0)
            listing = (
                browser
                if isinstance(browser, QListWidget)
                else browser.findChild(QListWidget)
            )
            if listing is not None:
                listing.setCurrentRow(-1)

        back.clicked.connect(return_to_browser)
        layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)

        hero = QFrame()
        hero.setObjectName("detailHero")
        heading = QHBoxLayout(hero)
        heading.setContentsMargins(18, 18, 20, 18)
        heading.setSpacing(22)
        cover: QLabel | None = None
        if show_artwork:
            cover = QLabel()
            cover.setObjectName("albumDetailCover")
            cover.setFixedSize(220, 220)
            cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
            heading.addWidget(cover)
        labels = QVBoxLayout()
        eyebrow = QLabel("ÁLBUM" if show_artwork else "COLECCIÓN")
        eyebrow.setObjectName("detailEyebrow")
        labels.addWidget(eyebrow)
        title_label = QLabel(title)
        title_label.setWordWrap(True)
        title_label.setObjectName("detailTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setWordWrap(True)
        subtitle_label.setObjectName("detailSubtitle")
        labels.addWidget(title_label)
        labels.addWidget(subtitle_label)
        labels.addStretch(1)
        heading.addLayout(labels, 1)
        play = QPushButton("Reproducir")
        play.setObjectName("primaryAction")
        play.setEnabled(False)
        heading.addWidget(play, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(hero)

        track_heading = QLabel("Canciones")
        track_heading.setObjectName("detailSectionTitle")
        layout.addWidget(track_heading)
        empty = QLabel(subtitle)
        empty.setObjectName("emptyState")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        table = TrackTableView()
        table.setObjectName("detailTrackTable")
        model = TrackTableModel(table)
        table.setModel(model)
        table.hide()
        layout.addWidget(empty, 1)
        layout.addWidget(table, 1)
        page.addWidget(detail)
        return page, title_label, subtitle_label, cover, table, model, empty, play

    def _build_home_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("homeHero")
        page.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(34, 30, 34, 30)
        layout.addStretch(1)
        eyebrow = QLabel("TU BIBLIOTECA MUSICAL")
        eyebrow.setObjectName("homeEyebrow")
        headline = QLabel("Toda tu música.\nUn solo lugar.")
        headline.setObjectName("homeHeadline")
        description = QLabel(
            "Conecta Jellyfin o añade una carpeta local para explorar y reproducir música."
        )
        description.setWordWrap(True)
        description.setObjectName("homeDescription")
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
        *,
        grid: str | None = None,
    ) -> tuple[QWidget, QListWidget, QLabel]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        empty = QLabel(empty_text)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        listing = (
            AlbumGridView()
            if grid == "albums"
            else ArtistGridView()
            if grid == "artists"
            else PlaylistGridView()
            if grid == "playlists"
            else QListWidget()
        )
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
        panel.setObjectName("queuePanel")
        panel.setFrameShape(QFrame.Shape.StyledPanel)
        panel.setMinimumWidth(220)
        panel.setMaximumWidth(480)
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

    def _build_player_bar(self) -> PlaybackBar:
        player = PlaybackBar(self.playback, self)
        self.cover_label = player.cover_label
        self.track_title = player.track_title
        self.track_artist = player.track_artist
        self.previous_button = player.previous_button
        self.play_button = player.play_button
        self.next_button = player.next_button
        self.current_time = player.current_time
        self.progress = player.progress
        self.total_time = player.total_time
        self.volume = player.volume
        self.queue_button = player.queue_button
        player.queue_toggled.connect(self._queue_panel.setVisible)
        return player

    def _connect_playback(self) -> None:
        self.playback.current_track_changed.connect(self._on_current_track)
        self.playback.queue_changed.connect(self._on_queue_changed)
        self.playback.position_changed.connect(self._on_position)
        self.playback.duration_changed.connect(self._on_duration)
        self.playback.playback_state_changed.connect(self._on_playback_state)
        self.playback.error_occurred.connect(self._on_playback_error)
        self.playback.track_requested.connect(self._stream_for_playback)

    @staticmethod
    def _player_button(icon: QStyle.StandardPixmap, name: str) -> QPushButton:
        button = QPushButton()
        button.setIcon(QApplication.style().standardIcon(icon))
        button.setAccessibleName(name)
        button.setToolTip(name)
        return button

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-size: 10px; font-weight: 600; letter-spacing: 1px;")
        return label

    def _select_page(self, index: int, *, record_history: bool = True) -> None:
        if not 0 <= index < len(self._page_names):
            return
        if self.search_field.text():
            self.search_field.blockSignals(True)
            self.search_field.clear()
            self.search_field.blockSignals(False)
            self._search_timer.stop()
        if record_history and index != self._current_page:
            del self._navigation_history[self._history_cursor + 1 :]
            self._navigation_history.append(index)
            self._history_cursor = len(self._navigation_history) - 1
        self._searching = False
        self._current_page = index
        self.page_title.setText(self._page_names[index])
        self._page_stack.setCurrentIndex(index)
        self._highlight_navigation(index)
        self._update_history_buttons()
        self._update_download_button()
        if index == 2:
            self._artwork_timer.start()

    def _highlight_navigation(self, index: int) -> None:
        self.sidebar.set_current_page(index)

    def _connect_jellyfin(self) -> None:
        dialog = ConnectDialog(self)
        if dialog.exec() != ConnectDialog.DialogCode.Accepted or dialog.session is None:
            return
        client = JellyfinClient(
            dialog.server.text(),
            device_id=dialog.session.device_id,
        )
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
        if self._closing:
            return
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
        if self._closing or source_id not in self._sources:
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
        self._refresh_downloads()

    def _on_source_failed(self, source_id: str, message: str) -> None:
        if self._closing or source_id not in self._sources:
            return
        self.statusBar().showMessage(
            f"No se pudo cargar {self._source_names.get(source_id, source_id)}: {message}",
            12000,
        )

    def _on_scan_finished(self, source_id: str) -> None:
        worker = self._scan_workers.pop(source_id, None)
        if worker is not None:
            worker.deleteLater()
        if not self._closing and source_id in self._pending_rescans:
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
        self.sync_review_page.set_sources(
            tuple(self._source_names.items())
        )
        has_sources = self.source_list.count() > 0
        self.source_list.setVisible(has_sources)
        self.source_empty_label.setVisible(not has_sources)
        selected_source_id = self._selected_source_id
        self._updating_source_selector = True
        self.source_selector.clear()
        self.source_selector.addItem("Todas las fuentes", None)
        for source_id, name in self._source_names.items():
            self.source_selector.addItem(name, source_id)
        selected_index = (
            self.source_selector.findData(selected_source_id)
            if selected_source_id is not None
            else 0
        )
        if selected_index < 0:
            selected_index = 0
            self._selected_source_id = None
        self.source_selector.setCurrentIndex(selected_index)
        self._updating_source_selector = False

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
            watcher.stop()
            watcher.deleteLater()
        self._update_source_label()
        self._refresh_views()
        self._refresh_downloads()
        self.statusBar().showMessage("Fuente quitada de la biblioteca.", 5000)

    def _refresh_devices(self) -> None:
        if self._closing:
            return
        if self._device_worker is not None and self._device_worker.isRunning():
            self._device_refresh_pending = True
            return
        self._device_refresh_pending = False
        self.device_page.set_loading(True)
        worker = _DeviceDiscoveryWorker(self._device_service)
        self._device_worker = worker
        worker.loaded.connect(self._on_devices_loaded)
        worker.failed.connect(self._on_devices_failed)
        worker.finished.connect(self._on_device_scan_finished)
        worker.start()

    def _on_devices_loaded(self, snapshot: DeviceDiscoverySnapshot) -> None:
        if self._closing:
            return
        self.device_page.set_loading(False)
        self.device_page.display_snapshot(snapshot)
        self.sync_review_page.set_devices(snapshot.devices)
        if snapshot.issues:
            self.statusBar().showMessage(
                f"Detección completada con {len(snapshot.issues)} aviso(s).", 8000
            )
        else:
            self.statusBar().showMessage(
                f"Detección completada: {len(snapshot.devices)} dispositivo(s).", 5000
            )

    def _on_devices_failed(self, message: str) -> None:
        if self._closing:
            return
        self.device_page.set_loading(False)
        self.device_page.display_failure(message)
        self.statusBar().showMessage(f"No se pudo detectar dispositivos: {message}", 10000)

    def _on_device_scan_finished(self) -> None:
        worker = self._device_worker
        self._device_worker = None
        if worker is not None:
            worker.deleteLater()
        if not self._closing and self._device_refresh_pending:
            QTimer.singleShot(0, self._refresh_devices)

    def _refresh_views(self) -> None:
        if self._closing:
            return
        selected_artist_id = self._selected_item_id(self.artist_list)
        selected_album_id = self._selected_item_id(self.album_list)
        selected_playlist_id = self._selected_item_id(self.playlist_list)
        selected_song_id = self._selected_track(
            self.song_list, self.song_model
        )
        selected_favorite_id = self._selected_track(
            self.favorites_table, self.favorites_model
        )
        selected_download_id = self._selected_track(
            self.downloads_table, self.downloads_model
        )
        snapshot = self.catalog.snapshot(self._selected_source_id)
        if self._local_playlists and (
            self._selected_source_id is None
            or self._selected_source_id == "ituna-local"
            or self._selected_source_id.startswith("local:")
        ):
            playlists = tuple(
                {
                    playlist.id: playlist
                    for playlist in (
                        *snapshot.playlists,
                        *self._local_playlists,
                    )
                }.values()
            )
            snapshot = LibrarySnapshot(
                libraries=snapshot.libraries,
                artists=snapshot.artists,
                albums=snapshot.albums,
                tracks=snapshot.tracks,
                playlists=playlists,
                duplicates=snapshot.duplicates,
            )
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
        self._restore_list_selection(self.artist_list, selected_artist_id)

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
            if pixmap is not None and not pixmap.isNull():
                row.setIcon(QIcon(pixmap))
            self.album_list.addItem(row)
        self._set_empty_state(
            self.album_list, self.album_empty, "Tus álbumes y portadas aparecerán aquí."
        )
        self._restore_list_selection(self.album_list, selected_album_id)

        self._displayed_tracks = tuple(
            sorted(snapshot.tracks, key=lambda item: item.title.casefold())
        )
        self._populate_song_list(
            self._displayed_tracks,
            selected_track_id=selected_song_id.id if selected_song_id else None,
        )
        favorite_tracks = tuple(
            track for track in snapshot.tracks if track.id in self._favorite_ids
        )
        self.favorites_model.set_tracks(favorite_tracks, snapshot)
        self._restore_table_selection(
            self.favorites_table,
            self.favorites_model,
            selected_favorite_id.id if selected_favorite_id else None,
        )
        self._set_table_empty_state(
            self.favorites_table,
            self.favorites_empty,
            len(favorite_tracks),
            (
                "No se pudieron cargar los favoritos. Revisa el archivo de "
                "configuración."
                if self._favorites_error
                else "Aún no has marcado canciones como favoritas."
            ),
        )
        self.favorites_remove_button.setEnabled(
            bool(favorite_tracks) and self._favorites_error is None
        )
        self._populate_downloads(
            snapshot,
            selected_track_id=selected_download_id.id if selected_download_id else None,
        )
        self.playlist_list.clear()
        playlists = tuple(snapshot.playlists)
        query = self.playlist_search_field.text().strip().casefold()
        if query:
            playlists = tuple(
                playlist
                for playlist in playlists
                if query in playlist.name.casefold()
            )
        if self.playlist_sort_selector.currentText() == "Número de canciones":
            playlists = tuple(
                sorted(
                    playlists,
                    key=lambda item: (-len(item.track_ids), item.name.casefold()),
                )
            )
        else:
            playlists = tuple(
                sorted(playlists, key=lambda item: item.name.casefold())
            )
        for playlist in playlists:
            row = QListWidgetItem(playlist.name)
            row.setData(Qt.ItemDataRole.UserRole, playlist)
            self.playlist_list.addItem(row)
        self._set_empty_state(
            self.playlist_list, self.playlist_empty, "No hay playlists disponibles."
        )
        self._restore_list_selection(self.playlist_list, selected_playlist_id)
        self._update_download_button()
        self.sync_review_page.set_sources(
            tuple(
                (source_id, name)
                for source_id, name in self._source_names.items()
            )
        )
        self.sync_review_page.set_playlists(snapshot.playlists)
        if self._current_page == 2:
            self._artwork_timer.start()

    def _selected_playlist(self) -> Playlist | None:
        row = self.playlist_list.currentItem()
        playlist = row.data(Qt.ItemDataRole.UserRole) if row is not None else None
        return playlist if isinstance(playlist, Playlist) else None

    def _save_local_playlists(self) -> bool:
        try:
            self._playlist_store.save(tuple(self._local_playlists))
        except PlaylistStoreError as error:
            QMessageBox.critical(self, "No se pudieron guardar las playlists", str(error))
            return False
        self._refresh_views()
        return True

    def _update_playlist_action_states(self, playlist: Playlist | None) -> None:
        mutable = playlist is not None and playlist.mutable
        self.playlist_rename_button.setEnabled(mutable)
        self.playlist_duplicate_button.setEnabled(playlist is not None)
        self.playlist_delete_button.setEnabled(mutable)
        self.playlist_export_button.setEnabled(playlist is not None)
        self.playlist_sync_button.setEnabled(playlist is not None)
        self.playlist_queue_button.setEnabled(
            bool(self.playlist_tracks_model.tracks)
        )
        self.playlist_remove_track_button.setEnabled(
            mutable
            and bool(self.playlist_tracks_table.currentIndex().isValid())
        )
        selected_row = self.playlist_tracks_table.currentIndex().row()
        track_count = len(self.playlist_tracks_model.tracks)
        self.playlist_move_up_button.setEnabled(
            mutable and 0 < selected_row < track_count
        )
        self.playlist_move_down_button.setEnabled(
            mutable and 0 <= selected_row < track_count - 1
        )
        self.playlist_detail_sync_button.setEnabled(playlist is not None)

    def _create_playlist(self) -> None:
        name, accepted = QInputDialog.getText(
            self, "Crear playlist", "Nombre:"
        )
        if not accepted:
            return
        try:
            playlist = self._playlist_store.create(name)
        except ValueError as error:
            QMessageBox.warning(self, "Nombre no válido", str(error))
            return
        self._local_playlists.append(playlist)
        if self._save_local_playlists():
            self.statusBar().showMessage("Playlist creada.", 4000)

    def _rename_selected_playlist(self) -> None:
        playlist = self._selected_playlist()
        if playlist is None or not playlist.mutable:
            return
        name, accepted = QInputDialog.getText(
            self, "Renombrar playlist", "Nombre:", text=playlist.name
        )
        if not accepted:
            return
        try:
            renamed = self._playlist_store.rename(playlist, name)
        except (PermissionError, ValueError) as error:
            QMessageBox.warning(self, "No se pudo renombrar", str(error))
            return
        self._local_playlists = [
            renamed if item.id == playlist.id else item
            for item in self._local_playlists
        ]
        self._save_local_playlists()

    def _move_playlist_track(self, offset: int) -> None:
        playlist = self._selected_playlist()
        index = self.playlist_tracks_table.currentIndex()
        if playlist is None or not playlist.mutable or not index.isValid():
            return
        track = self.playlist_tracks_model.track_at(index.row())
        if track is None:
            return
        ids = list(playlist.track_ids)
        try:
            position = ids.index(track.id)
        except ValueError:
            return
        target = position + offset
        if target < 0 or target >= len(ids):
            return
        ids[position], ids[target] = ids[target], ids[position]
        updated = self._playlist_store.replace_tracks(playlist, ids)
        self._local_playlists = [
            updated if item.id == playlist.id else item
            for item in self._local_playlists
        ]
        if self._save_local_playlists():
            self.playlist_tracks_table.setCurrentIndex(
                self.playlist_tracks_model.index(target, 0)
            )

    def _duplicate_selected_playlist(self) -> None:
        playlist = self._selected_playlist()
        if playlist is None:
            return
        duplicate = self._playlist_store.duplicate(playlist)
        self._local_playlists.append(duplicate)
        if self._save_local_playlists():
            self.statusBar().showMessage("Playlist duplicada.", 4000)

    def _delete_selected_playlist(self) -> None:
        playlist = self._selected_playlist()
        if playlist is None or not playlist.mutable:
            return
        answer = QMessageBox.question(
            self,
            "Eliminar playlist",
            f'¿Eliminar "{playlist.name}"? Los archivos no se borrarán.',
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._local_playlists = [
            item for item in self._local_playlists if item.id != playlist.id
        ]
        self._save_local_playlists()

    def _import_playlist(self) -> None:
        source_text, _filter = QFileDialog.getOpenFileName(
            self,
            "Importar playlist",
            str(Path.home()),
            "Playlists (*.m3u *.m3u8);;Todos los archivos (*)",
        )
        if not source_text:
            return
        source = Path(source_text)
        name = source.stem
        try:
            playlist = self._playlist_store.import_m3u(
                name,
                source,
                self.catalog.snapshot(self._selected_source_id).tracks,
            )
        except (OSError, UnicodeDecodeError, ValueError) as error:
            QMessageBox.warning(self, "No se pudo importar", str(error))
            return
        self._local_playlists.append(playlist)
        self._save_local_playlists()

    def _export_selected_playlist(self) -> None:
        playlist = self._selected_playlist()
        if playlist is None:
            return
        destination_text, _filter = QFileDialog.getSaveFileName(
            self,
            "Exportar playlist",
            str(Path.home() / f"{playlist.name}.m3u"),
            "M3U (*.m3u);;M3U8 (*.m3u8)",
        )
        if not destination_text:
            return
        destination = Path(destination_text)
        try:
            self._playlist_store.export_m3u(
                playlist,
                destination,
                self.catalog.snapshot(self._selected_source_id).tracks,
                extended=destination.suffix.casefold() in {".m3u8", ".m3u"},
            )
        except OSError as error:
            QMessageBox.warning(self, "No se pudo exportar", str(error))
            return
        self.statusBar().showMessage("Playlist exportada.", 5000)

    def _queue_selected_playlist(self) -> None:
        if self.playlist_tracks_model.tracks:
            tracks = self.playlist_tracks_model.tracks
            self.playback.queue_tracks(tracks)

    def _remove_selected_track_from_playlist(self) -> None:
        playlist = self._selected_playlist()
        index = self.playlist_tracks_table.currentIndex()
        if playlist is None or not playlist.mutable or not index.isValid():
            return
        track = self.playlist_tracks_model.track_at(index.row())
        if track is None:
            return
        remaining = tuple(
            track_id
            for track_id in playlist.track_ids
            if track_id != track.id
        )
        renamed = self._playlist_store.replace_tracks(playlist, remaining)
        self._local_playlists = [
            renamed if item.id == playlist.id else item
            for item in self._local_playlists
        ]
        self._save_local_playlists()

    def _sync_selected_playlist(self) -> None:
        playlist = self._selected_playlist()
        if playlist is None:
            return
        self.sync_review_page.select_playlist(playlist.id)
        self._select_page(8)

    def _create_virtual_sync_target(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self,
            "Elegir directorio para el dispositivo virtual",
            str(Path.home()),
        )
        if not directory:
            return
        target = VirtualSyncTarget(Path(directory))
        sync_target = target.sync_target()
        self._virtual_targets[sync_target.id] = target
        self.sync_review_page.add_virtual_target(
            sync_target.id, sync_target.name
        )
        self.statusBar().showMessage(
            "Destino virtual creado. Ningún dispositivo físico será modificado.",
            8000,
        )

    def _prepare_sync_plan(self, device_id: str, playlist_ids: object) -> None:
        if not isinstance(playlist_ids, tuple):
            return
        snapshot = self.catalog.snapshot(self._selected_source_id)
        snapshot_playlists = tuple(
            {
                playlist.id: playlist
                for playlist in (*snapshot.playlists, *self._local_playlists)
            }.values()
        )
        selected = tuple(
            playlist
            for playlist in snapshot_playlists
            if playlist.id in playlist_ids
        )
        virtual = self._virtual_targets.get(device_id)
        if virtual is not None:
            target = virtual.sync_target()
            mappings = virtual.mappings()
        else:
            target = SyncTarget(
                device_id,
                "Dispositivo detectado (solo lectura)",
                writable=False,
            )
            mappings = ()
        plan = SyncPlanner().plan(
            target=target,
            playlists=selected,
            tracks=snapshot.tracks,
            mappings=mappings,
        )
        self._sync_plan = plan
        self.sync_review_page.set_plan(plan)

    def _execute_sync_plan(self, plan_id: str) -> None:
        plan = self._sync_plan
        if plan is None or plan.id != plan_id or not plan.is_ready:
            return
        virtual = self._virtual_targets.get(plan.target.id)
        if virtual is None:
            QMessageBox.warning(
                self,
                "Sin adaptador seguro",
                "Sólo se puede confirmar el destino virtual. "
                "La escritura real permanece deshabilitada.",
            )
            return
        snapshot = self.catalog.snapshot(self._selected_source_id)
        playlists = tuple(
            {
                playlist.id: playlist
                for playlist in (*snapshot.playlists, *self._local_playlists)
            }.values()
        )
        try:
            results = virtual.execute(
                plan,
                snapshot.tracks,
                playlists,
            )
        except PermissionError as error:
            QMessageBox.critical(self, "No se pudo sincronizar", str(error))
            return
        completed_plan = replace(
            plan,
            operations=results,
        )
        self._sync_plan = completed_plan
        self.sync_review_page.set_plan(completed_plan)
        try:
            association_states = tuple(
                PlaylistSyncState(
                    plan.target.id,
                    playlist_id,
                    "synced",
                )
                for playlist_id in plan.playlist_ids
            )
            self._sync_associations.extend(association_states)
            self._sync_state_store.save_associations(
                tuple(self._sync_associations)
            )
            self._sync_state_store.record_operations(
                plan.id,
                plan.target.id,
                results,
            )
        except SyncStateStoreError as error:
            QMessageBox.warning(
                self,
                "Sincronización realizada",
                f"La operación terminó, pero no se pudo guardar su registro: {error}",
            )
        self.statusBar().showMessage(
            "Sincronización virtual completada. No se tocó ningún dispositivo físico.",
            8000,
        )

    @staticmethod
    def _selected_item_id(listing: QListWidget) -> str | None:
        item = listing.currentItem()
        entity = item.data(Qt.ItemDataRole.UserRole) if item else None
        item_id = getattr(entity, "id", None)
        return item_id if isinstance(item_id, str) else None

    @staticmethod
    def _restore_list_selection(
        listing: QListWidget, item_id: str | None
    ) -> None:
        if item_id is None:
            return
        for row in range(listing.count()):
            item = listing.item(row)
            entity = item.data(Qt.ItemDataRole.UserRole)
            if getattr(entity, "id", None) == item_id:
                listing.setCurrentItem(item)
                return

    @staticmethod
    def _restore_table_selection(
        table: TrackTableView,
        model: TrackTableModel,
        track_id: str | None,
    ) -> None:
        if track_id is None:
            return
        for row, track in enumerate(model.tracks):
            if track.id == track_id:
                index = model.index(row, 0)
                table.setCurrentIndex(index)
                table.selectionModel().select(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                return

    @staticmethod
    def _set_empty_state(
        listing: QListWidget, empty: QLabel, message: str
    ) -> None:
        has_items = listing.count() > 0
        empty.setText(message)
        empty.setVisible(not has_items)
        listing.setVisible(has_items)

    def _populate_song_list(
        self,
        tracks: tuple[Track, ...],
        *,
        selected_track_id: str | None = None,
    ) -> None:
        snapshot = self.catalog.snapshot(self._selected_source_id)
        self.song_model.set_tracks(tracks, snapshot)
        self._restore_table_selection(
            self.song_list, self.song_model, selected_track_id
        )
        self._set_table_empty_state(
            self.song_list, self.song_empty, len(tracks), "No hay canciones."
        )
        self._update_favorite_action()

    def _selected_track(
        self, table: TrackTableView, model: TrackTableModel
    ) -> Track | None:
        index = table.currentIndex()
        return model.track_at(index.row()) if index.isValid() else None

    def _update_track_actions(self, table: TrackTableView) -> None:
        model = table.model()
        selected = (
            self._selected_track(table, model)
            if isinstance(model, TrackTableModel)
            else None
        )
        if table is self.song_list:
            self.song_play_button.setEnabled(selected is not None)
            self.song_favorite_button.setEnabled(
                selected is not None and self._favorites_error is None
            )
        elif table is self.favorites_table:
            self.favorites_play_button.setEnabled(selected is not None)
            self.favorites_remove_button.setEnabled(
                selected is not None and self._favorites_error is None
            )
        elif table is self.downloads_table:
            self.downloads_play_button.setEnabled(selected is not None)
        self._update_favorite_action()
        self._update_download_button()

    def _selected_track_for_page(self) -> Track | None:
        table_model = {
            1: (self.artist_tracks_table, self.artist_tracks_model),
            2: (self.album_tracks_table, self.album_tracks_model),
            3: (self.song_list, self.song_model),
            4: (self.playlist_tracks_table, self.playlist_tracks_model),
            5: (self.favorites_table, self.favorites_model),
        }.get(self._current_page)
        if table_model is None:
            return None
        return self._selected_track(*table_model)

    def _update_download_button(self) -> None:
        button = getattr(self, "download_selected_button", None)
        if button is None:
            return
        track = self._selected_track_for_page()
        source = self._sources.get(track.source_id) if track is not None else None
        if track is None:
            button.setText("Guardar en…")
            button.setEnabled(False)
            button.setToolTip(
                "Selecciona una canción para ver las acciones de guardado."
            )
            return
        if isinstance(source, JellyfinSource):
            if track.id in self._download_paths:
                button.setText("En Descargas")
                button.setEnabled(False)
                button.setToolTip(
                    "Esta canción ya está registrada en Descargas."
                )
            elif track.id in self._permanent_download_ids:
                button.setText("Descargando…")
                button.setEnabled(False)
                button.setToolTip("La descarga de esta canción está en curso.")
            else:
                button.setText("Guardar permanentemente…")
                button.setEnabled(not self._closing and not self._download_workers)
                button.setToolTip(
                    "Descarga permanente desde Jellyfin a la ubicación que elijas. "
                    "No afecta al streaming ni a su caché temporal."
                )
            return
        if isinstance(source, LocalLibrarySource) or track.location:
            button.setText("Archivo local")
            button.setToolTip(
                "Este audio ya está en el equipo. Usa el menú contextual de la canción "
                "para abrir su ubicación o exportar una copia."
            )
        else:
            button.setText("Fuente desconectada")
            button.setToolTip(
                "La fuente de esta canción no está disponible en esta sesión."
            )
        button.setEnabled(False)

    def _show_track_context_menu(
        self, table: TrackTableView, position
    ) -> None:
        index = table.indexAt(position)
        model = table.model()
        if not index.isValid() or not isinstance(model, TrackTableModel):
            return
        track = model.track_at(index.row())
        if track is None:
            return
        table.setCurrentIndex(index)
        source = self._sources.get(track.source_id)
        menu = QMenu(table)
        play_action = menu.addAction("Reproducir")
        menu.addSeparator()
        if isinstance(source, JellyfinSource):
            already_downloaded = track.id in self._download_paths
            downloading = track.id in self._permanent_download_ids
            download_action = menu.addAction(
                "En Descargas"
                if already_downloaded
                else "Descargando…"
                if downloading
                else "Descargar permanentemente…"
            )
            download_action.setEnabled(
                not already_downloaded
                and not downloading
                and not self._download_workers
            )
            download_action.setToolTip(
                "La caché de reproducción es temporal; esta acción guarda un archivo."
            )
        else:
            location = Path(track.location) if track.location else None
            open_action = menu.addAction("Abrir ubicación del archivo")
            open_action.setEnabled(location is not None and location.is_file())
            export_action = menu.addAction("Exportar una copia…")
            export_action.setEnabled(location is not None and location.is_file())
            if location is None or not location.is_file():
                reason = "La ruta local del archivo no está disponible."
                open_action.setToolTip(reason)
                export_action.setToolTip(reason)
        playlist_actions: dict[object, Playlist] = {}
        playlist_menu = menu.addMenu("Añadir a una playlist local")
        mutable_playlists = [
            playlist
            for playlist in self._local_playlists
        ]
        if mutable_playlists:
            for playlist in mutable_playlists:
                action = playlist_menu.addAction(playlist.name)
                playlist_actions[action] = playlist
        else:
            empty_action = playlist_menu.addAction("Crea una playlist primero")
            empty_action.setEnabled(False)
        menu.addSeparator()
        favorite_action = menu.addAction(
            "Quitar de favoritos"
            if track.id in self._favorite_ids
            else "Añadir a favoritos"
        )
        favorite_action.setEnabled(self._favorites_error is None)
        selected = menu.exec(table.viewport().mapToGlobal(position))
        if selected is play_action:
            self._play_table_track(model, index)
        elif isinstance(source, JellyfinSource) and selected is download_action:
            self._start_permanent_download(track)
        elif not isinstance(source, JellyfinSource):
            if selected is open_action:
                self._open_track_location(track)
            elif selected is export_action:
                self._export_local_track(track)
        elif selected in playlist_actions:
            playlist = playlist_actions[selected]
            updated = self._playlist_store.replace_tracks(
                playlist,
                (*playlist.track_ids, track.id),
            )
            self._local_playlists = [
                updated if item.id == playlist.id else item
                for item in self._local_playlists
            ]
            self._save_local_playlists()
        if selected is favorite_action:
            self._toggle_favorite(track)

    def _open_track_location(self, track: Track) -> None:
        if not track.location:
            return
        path = Path(track.location)
        if not path.is_file():
            self.statusBar().showMessage(
                "No se encuentra el archivo local en su ubicación original.", 8000
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent))):
            self.statusBar().showMessage(
                "No se pudo abrir la carpeta del archivo.", 8000
            )

    def _export_local_track(self, track: Track) -> None:
        if not track.location:
            return
        source_path = Path(track.location)
        if not source_path.is_file():
            self.statusBar().showMessage(
                "No se encuentra el archivo local para exportar.", 8000
            )
            return
        safe_title = re.sub(r'[\\/:*?"<>|]+', "_", track.title).strip(" .")
        extension = source_path.suffix or ".audio"
        destination_text, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Exportar una copia del archivo local",
            str(Path.home() / f"{safe_title or 'audio'}{extension}"),
            "Archivos de audio (*)",
        )
        if not destination_text:
            return
        if track.id in self._export_workers:
            self.statusBar().showMessage(
                "Ya se está exportando una copia de esta canción.", 6000
            )
            return
        worker = _TrackExportWorker(
            track.id, source_path, Path(destination_text)
        )
        self._export_workers[track.id] = worker
        worker.copied.connect(self._on_track_exported)
        worker.failed.connect(self._on_track_export_failed)
        worker.cancelled.connect(self._on_track_export_cancelled)
        worker.finished.connect(
            lambda track_id=track.id: self._on_export_finished(track_id)
        )
        worker.start()

    def _update_favorite_action(self, *_args) -> None:
        track = self._selected_track(self.song_list, self.song_model)
        if track is None:
            self.song_favorite_button.setText("Añadir a favoritos")
            return
        self.song_favorite_button.setText(
            "Quitar de favoritos"
            if track.id in self._favorite_ids
            else "Añadir a favoritos"
        )

    @staticmethod
    def _set_table_empty_state(
        table: TrackTableView,
        empty: QLabel,
        count: int,
        message: str,
    ) -> None:
        empty.setText(message)
        empty.setVisible(count == 0)
        table.setVisible(count > 0)

    def _populate_downloads(
        self,
        snapshot: LibrarySnapshot,
        *,
        selected_track_id: str | None = None,
    ) -> None:
        tracks = tuple(
            replace(track, location=str(path))
            for track in snapshot.tracks
            if (path := self._download_paths.get(track.id)) is not None
            and path.is_file()
        )
        self.downloads_model.set_tracks(tracks, snapshot)
        self._restore_table_selection(
            self.downloads_table, self.downloads_model, selected_track_id
        )
        self._set_table_empty_state(
            self.downloads_table,
            self.downloads_empty,
            len(tracks),
            (
                "No se pudieron leer las descargas. Revisa el archivo de "
                "configuración."
                if self._download_error
                else "Las descargas permanentes solicitadas aparecerán aquí. "
                "La caché de reproducción es temporal y no se muestra en esta lista."
            ),
        )

    def _refresh_downloads(self) -> None:
        if self._closing:
            return
        self._populate_downloads(
            self.catalog.snapshot(self._selected_source_id)
        )

    def _schedule_search(self, _query: str) -> None:
        if not self._closing:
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
        self._displayed_tracks = self.catalog.search(
            query, source_id=self._selected_source_id
        )
        self._populate_song_list(self._displayed_tracks)

    def _request_album_artwork(self) -> None:
        if self._closing or self._current_page != 2:
            return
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
            self._queue_album_artwork(album)

    def _queue_album_artwork(self, album: Album) -> None:
        if album.artwork_uri:
            resource_key = f"file:{album.artwork_uri}"
            loader: Callable[[], bytes | Path | None] = (
                lambda path=Path(album.artwork_uri): path
            )
            local_file = True
        else:
            source = self._sources.get(album.source_id)
            if not album.artwork_item_id or not isinstance(source, JellyfinSource):
                return
            resource_key = f"jellyfin:{album.artwork_item_id}"
            loader = (
                lambda current_source=source, item_id=album.artwork_item_id:
                current_source.artwork(item_id)
            )
            local_file = False
        key = (album.source_id, resource_key)
        if (
            key in self._requested_art
            or key in self._loaded_art
            or key in self._failed_art
        ):
            return
        self._requested_art.add(key)
        signals = _ArtworkSignals(self)
        task = _ArtworkTask(
            album.id,
            album.source_id,
            resource_key,
            loader,
            local_file=local_file,
            signals=signals,
        )
        signals.finished.connect(self._on_artwork_loaded)
        self._art_tasks.add(task)
        self._art_pool.start(task)

    def _queue_track_artwork(self, track: Track) -> None:
        if self._closing:
            return
        if track.artwork_uri:
            target_id = track.album_id or f"track:{track.id}"
            resource_key = f"file:{track.artwork_uri}"
            key = (track.source_id, resource_key)
            if (
                target_id not in self._album_pixmaps
                and key not in self._requested_art
                and key not in self._loaded_art
                and key not in self._failed_art
                and len(self._art_tasks) < 4
            ):
                self._requested_art.add(key)
                signals = _ArtworkSignals(self)
                task = _ArtworkTask(
                    target_id,
                    track.source_id,
                    resource_key,
                    lambda path=Path(track.artwork_uri): path,
                    local_file=True,
                    signals=signals,
                )
                signals.finished.connect(self._on_artwork_loaded)
                self._art_tasks.add(task)
                self._art_pool.start(task)
            return
        if track.album_id and track.album_id not in self._album_pixmaps:
            album = next(
                (
                    candidate
                    for candidate in self.catalog.snapshot().albums
                    if candidate.id == track.album_id
                ),
                None,
            )
            if album is not None:
                self._queue_album_artwork(album)

    def _on_artwork_loaded(
        self,
        album_id: str,
        source_id: str,
        item_id: str,
        image: QImage | None,
        error: str,
        task: _ArtworkTask,
    ) -> None:
        self._art_tasks.discard(task)
        if self._closing:
            return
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
        if image.isNull():
            self._failed_art.add(key)
            self.statusBar().showMessage("La portada no es una imagen válida.", 7000)
            self._artwork_timer.start()
            return
        pixmap = QPixmap.fromImage(image)
        self._album_pixmaps[album_id] = pixmap
        for index in range(self.album_list.count()):
            row = self.album_list.item(index)
            album = row.data(Qt.ItemDataRole.UserRole)
            if isinstance(album, Album) and album.id == album_id:
                row.setIcon(QIcon(pixmap))
                break
        self._update_album_detail_cover()
        self._update_current_cover()
        self._artwork_timer.start()

    def _on_artist_selected(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        artist = (
            current.data(Qt.ItemDataRole.UserRole)
            if current is not None
            else None
        )
        if not isinstance(artist, Artist):
            self._reset_inspector(
                self.artist_detail_title,
                self.artist_detail_subtitle,
                self.artist_tracks_model,
                self.artist_tracks_table,
                self.artist_detail_empty,
                self.artist_play_button,
                "Selecciona un artista",
                "Sus canciones aparecerán aquí.",
            )
            self._artist_page.setCurrentIndex(0)
            return
        tracks = self.catalog.tracks_for_artist(
            artist, source_id=self._selected_source_id
        )
        self.artist_detail_title.setText(artist.name)
        self.artist_detail_subtitle.setText(f"{len(tracks)} canciones")
        self._artist_page.setCurrentIndex(1)
        self._show_inspector_tracks(
            self.artist_tracks_model,
            self.artist_tracks_table,
            self.artist_detail_empty,
            self.artist_play_button,
            tracks,
            "Este artista aún no tiene canciones en la fuente seleccionada.",
        )

    def _on_album_selected(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        album = (
            current.data(Qt.ItemDataRole.UserRole)
            if current is not None
            else None
        )
        if not isinstance(album, Album):
            self._reset_inspector(
                self.album_detail_title,
                self.album_detail_subtitle,
                self.album_tracks_model,
                self.album_tracks_table,
                self.album_detail_empty,
                self.album_play_button,
                "Selecciona un álbum",
                "Elige un álbum para consultar su contenido.",
            )
            self.album_detail_cover.clear()
            self._album_page.setCurrentIndex(0)
            return
        tracks = self.catalog.tracks_for_album(
            album, source_id=self._selected_source_id
        )
        artists = {artist.id: artist.name for artist in self.catalog.snapshot().artists}
        names = ", ".join(
            artists.get(artist_id, "") for artist_id in album.artist_ids
        )
        subtitle = " · ".join(
            value for value in (names, str(album.year) if album.year else "") if value
        )
        self.album_detail_title.setText(album.title)
        self.album_detail_subtitle.setText(subtitle or f"{len(tracks)} canciones")
        self._album_page.setCurrentIndex(1)
        self._show_inspector_tracks(
            self.album_tracks_model,
            self.album_tracks_table,
            self.album_detail_empty,
            self.album_play_button,
            tracks,
            "Este álbum no tiene canciones en la fuente seleccionada.",
        )
        self._update_album_detail_cover()
        if album.artwork_uri or album.artwork_item_id:
            self._queue_album_artwork(album)

    def _on_playlist_selected(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        playlist = (
            current.data(Qt.ItemDataRole.UserRole)
            if current is not None
            else None
        )
        if not isinstance(playlist, Playlist):
            self._reset_inspector(
                self.playlist_detail_title,
                self.playlist_detail_subtitle,
                self.playlist_tracks_model,
                self.playlist_tracks_table,
                self.playlist_detail_empty,
                self.playlist_play_button,
                "Selecciona una playlist",
                "Sus canciones aparecerán aquí.",
            )
            self._playlist_page.setCurrentIndex(0)
            self._update_playlist_action_states(None)
            return
        tracks = self.catalog.tracks_for_playlist(
            playlist, source_id=self._selected_source_id
        )
        if playlist.source_id == "ituna-local":
            tracks_by_id = {
                track.id: track
                for track in self.catalog.snapshot(self._selected_source_id).tracks
            }
            tracks = tuple(
                tracks_by_id[track_id]
                for track_id in playlist.track_ids
                if track_id in tracks_by_id
            )
        self.playlist_detail_title.setText(playlist.name)
        total = sum(track.duration_seconds or 0 for track in tracks)
        minutes, seconds = divmod(int(total), 60)
        source_label = (
            "Biblioteca local"
            if playlist.source_id.startswith("local:")
            or playlist.source_id == "ituna-local"
            else "Jellyfin"
            if playlist.source_id == "jellyfin"
            else "Otra fuente"
        )
        self.playlist_detail_subtitle.setText(
            f"{len(tracks)} canciones · {minutes}:{seconds:02d} · {source_label}"
        )
        self._playlist_page.setCurrentIndex(1)
        self._show_inspector_tracks(
            self.playlist_tracks_model,
            self.playlist_tracks_table,
            self.playlist_detail_empty,
            self.playlist_play_button,
            tracks,
            "Esta playlist no tiene canciones disponibles.",
        )
        self._update_playlist_action_states(playlist)

    def _show_inspector_tracks(
        self,
        model: TrackTableModel,
        table: TrackTableView,
        empty: QLabel,
        play: QPushButton,
        tracks: tuple[Track, ...],
        empty_text: str,
    ) -> None:
        model.set_tracks(tracks, self.catalog.snapshot(self._selected_source_id))
        self._set_table_empty_state(table, empty, len(tracks), empty_text)
        play.setEnabled(bool(tracks))

    def _reset_inspector(
        self,
        title: QLabel,
        subtitle: QLabel,
        model: TrackTableModel,
        table: TrackTableView,
        empty: QLabel,
        play: QPushButton,
        title_text: str,
        empty_text: str,
    ) -> None:
        title.setText(title_text)
        subtitle.setText("")
        model.set_tracks((), self.catalog.snapshot(self._selected_source_id))
        self._set_table_empty_state(table, empty, 0, empty_text)
        play.setEnabled(False)

    def _update_album_detail_cover(self) -> None:
        row = self.album_list.currentItem()
        album = (
            row.data(Qt.ItemDataRole.UserRole) if row is not None else None
        )
        if not isinstance(album, Album):
            return
        pixmap = self._album_pixmaps.get(album.id)
        if pixmap is None or pixmap.isNull():
            self.album_detail_cover.clear()
            self.album_detail_cover.setText("Portada no disponible")
            return
        self.album_detail_cover.setPixmap(
            pixmap.scaled(
                self.album_detail_cover.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _play_selected_artist(self) -> None:
        if self.artist_tracks_model.tracks:
            self._play_tracks(self.artist_tracks_model.tracks)

    def _play_selected_album(self) -> None:
        if self.album_tracks_model.tracks:
            self._play_tracks(self.album_tracks_model.tracks)

    def _play_selected_playlist(self) -> None:
        if self.playlist_tracks_model.tracks:
            self._play_tracks(self.playlist_tracks_model.tracks)

    def _play_table_track(
        self, model: TrackTableModel, index: QModelIndex
    ) -> None:
        track = model.track_at(index.row())
        if track is None:
            return
        try:
            start_index = model.tracks.index(track)
        except ValueError:
            return
        self.playback.play_queue(model.tracks, start_index)

    def _play_artist(self, row: QListWidgetItem) -> None:
        artist = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(artist, Artist):
            self._play_tracks(
                self.catalog.tracks_for_artist(
                    artist, source_id=self._selected_source_id
                )
            )

    def _play_album(self, row: QListWidgetItem) -> None:
        album = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(album, Album):
            self._play_tracks(
                self.catalog.tracks_for_album(
                    album, source_id=self._selected_source_id
                )
            )

    def _play_song(self, index: QModelIndex) -> None:
        self._play_table_track(self.song_model, index)

    def _play_selected_song(self) -> None:
        self._play_table_track(self.song_model, self.song_list.currentIndex())

    def _play_playlist(self, row: QListWidgetItem) -> None:
        playlist = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(playlist, Playlist):
            self._play_tracks(
                self.catalog.tracks_for_playlist(
                    playlist, source_id=self._selected_source_id
                )
            )

    def _play_favorite(self, index: QModelIndex) -> None:
        self._play_table_track(self.favorites_model, index)

    def _play_selected_favorite(self) -> None:
        self._play_table_track(
            self.favorites_model, self.favorites_table.currentIndex()
        )

    def _play_download(self, index: QModelIndex) -> None:
        self._play_table_track(self.downloads_model, index)

    def _play_selected_download(self) -> None:
        self._play_table_track(
            self.downloads_model, self.downloads_table.currentIndex()
        )

    def _toggle_selected_song_favorite(self) -> None:
        track = self._selected_track(self.song_list, self.song_model)
        if track is not None:
            self._toggle_favorite(track)

    def _remove_selected_favorite(self) -> None:
        track = self._selected_track(
            self.favorites_table, self.favorites_model
        )
        if track is not None:
            self._toggle_favorite(track, favorite=False)

    def _toggle_favorite(
        self, track: Track, *, favorite: bool | None = None
    ) -> None:
        if self._favorites_error:
            self.statusBar().showMessage(self._favorites_error, 10000)
            return
        favorite_ids = set(self._favorite_ids)
        should_favorite = (
            track.id not in favorite_ids if favorite is None else favorite
        )
        if should_favorite:
            favorite_ids.add(track.id)
        else:
            favorite_ids.discard(track.id)
        try:
            self._favorites_store.save(frozenset(favorite_ids))
        except FavoritesStoreError as error:
            self.statusBar().showMessage(str(error), 10000)
            return
        self._favorite_ids = favorite_ids
        self._refresh_views()
        self.statusBar().showMessage(
            "Añadida a favoritos." if should_favorite else "Quitada de favoritos.",
            4000,
        )

    def _play_queued_item(self, row: QListWidgetItem) -> None:
        index = row.data(Qt.ItemDataRole.UserRole)
        if isinstance(index, int):
            self.playback.play_index(index)

    def _play_tracks(self, tracks: tuple[Track, ...]) -> None:
        if tracks:
            self.playback.play_queue(tracks)

    def _stream_for_playback(self, track: Track) -> None:
        source = self._sources.get(track.source_id)
        if not isinstance(source, JellyfinSource):
            self.playback.fail_track(
                track.id, "No se encuentra la fuente de transmisión Jellyfin."
            )
            return
        try:
            cached_path = source.cached_track_path(track)
            if cached_path.is_file() and cached_path.stat().st_size > 0:
                self.playback.play_local_path(track.id, cached_path)
                self.statusBar().showMessage(
                    "Reproduciendo desde la caché temporal.", 4000
                )
                return
            stream_url = self._stream_proxy.url_for(source, track)
        except (OSError, ValueError) as error:
            self.playback.fail_track(track.id, str(error))
            return
        self.playback.play_stream_url(track.id, stream_url)
        self.statusBar().showMessage(
            "Transmitiendo desde Jellyfin; no se ha iniciado una descarga permanente.",
            5000,
        )

    def _download_selected_track(self) -> None:
        track = self._selected_track_for_page()
        if track is None:
            self.statusBar().showMessage(
                "Selecciona una canción de Jellyfin para descargarla.", 6000
            )
            return
        self._start_permanent_download(track)

    def _start_permanent_download(self, track: Track) -> None:
        source = self._sources.get(track.source_id)
        if not isinstance(source, JellyfinSource):
            self.statusBar().showMessage(
                "Este archivo no procede de Jellyfin. Usa Exportar copia para "
                "copiar una canción local.",
                6000,
            )
            return
        if track.id in self._download_paths:
            self.statusBar().showMessage(
                "Esta canción ya está registrada en Descargas.", 5000
            )
            return
        if self._download_workers:
            self.statusBar().showMessage(
                "Espera a que termine la descarga activa antes de iniciar otra.",
                6000,
            )
            return
        extension = (track.format or "audio").casefold().lstrip(".")
        if not re.fullmatch(r"[a-z0-9]{1,8}", extension):
            extension = "audio"
        safe_title = re.sub(r'[\\/:*?"<>|]+', "_", track.title).strip(" .")
        if not safe_title:
            safe_title = "audio"
        suggested_path = Path.home() / f"{safe_title}.{extension}"
        destination_text, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Descargar canción permanentemente",
            str(suggested_path),
            "Archivos de audio (*)",
        )
        if not destination_text:
            return
        destination = Path(destination_text)
        worker = _PermanentDownloadWorker(source, track, destination)
        self._download_workers[track.id] = worker
        self._permanent_download_ids.add(track.id)
        worker.downloaded.connect(self._on_media_downloaded)
        worker.failed.connect(self._on_media_download_failed)
        worker.cancelled.connect(self._on_media_download_cancelled)
        worker.progress.connect(self._on_download_progress)
        worker.finished.connect(
            lambda track_id=track.id: self._on_download_finished(track_id)
        )
        worker.start()
        self.download_progress.setRange(0, 0)
        self.download_progress.show()
        self.download_cancel_button.setEnabled(True)
        self.download_cancel_button.setText("Cancelar")
        self.download_cancel_button.show()
        self._update_download_button()
        self.statusBar().showMessage(
            f"Descargando «{track.title}» desde Jellyfin…"
        )

    def _on_media_downloaded(self, track_id: str, path: Path) -> None:
        downloads = {**self._download_paths, track_id: path}
        try:
            self._downloads_store.save(downloads)
            self._download_paths = downloads
            self._download_error = None
        except DownloadsStoreError as error:
            self._download_error = str(error)
            if not self._closing:
                self.statusBar().showMessage(
                    "El archivo terminó de descargarse, pero no se registró en "
                    f"Descargas: {error}",
                    12000,
                )
            return
        if not self._closing:
            self._refresh_downloads()
            self.statusBar().showMessage(
                "Descarga permanente completada y añadida a Descargas.", 6000
            )

    def _on_media_download_failed(self, track_id: str, message: str) -> None:
        if self._closing:
            return
        self.statusBar().showMessage(message, 15000)

    def _on_media_download_cancelled(self, _track_id: str) -> None:
        if not self._closing:
            self.statusBar().showMessage(
                "Descarga cancelada. El archivo parcial se descartó y no se añadió "
                "a Descargas.",
                8000,
            )

    def _on_track_exported(self, _track_id: str, destination: str) -> None:
        if not self._closing:
            self.statusBar().showMessage(
                f"Copia local exportada: {destination}", 8000
            )

    def _on_track_export_failed(self, _track_id: str, message: str) -> None:
        if not self._closing:
            self.statusBar().showMessage(
                f"No se pudo exportar la copia local: {message}", 12000
            )

    def _on_track_export_cancelled(self, _track_id: str) -> None:
        if not self._closing:
            self.statusBar().showMessage("Exportación cancelada.", 5000)

    def _on_export_finished(self, track_id: str) -> None:
        worker = self._export_workers.pop(track_id, None)
        if worker is not None:
            worker.deleteLater()

    def _on_download_finished(self, track_id: str) -> None:
        worker = self._download_workers.pop(track_id, None)
        if worker is not None:
            worker.deleteLater()
        self._permanent_download_ids.discard(track_id)
        self._finish_download_status()
        if not self._closing:
            self._refresh_downloads()
            self._update_download_button()

    def _on_current_track(self, track: Track | None) -> None:
        if self._closing:
            return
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
        self._queue_track_artwork(track)
        self._update_current_cover()

    def _update_current_cover(self) -> None:
        if self._closing:
            return
        track = self.playback.current_track
        pixmap: QPixmap | None = None
        if track is not None:
            target_id = track.album_id or f"track:{track.id}"
            pixmap = self._album_pixmaps.get(target_id)
            if pixmap is None:
                self._queue_track_artwork(track)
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
        if self._closing:
            return
        self.queue_list.clear()
        for index, track in enumerate(tracks):
            row = QListWidgetItem(track.title)
            row.setData(Qt.ItemDataRole.UserRole, index)
            self.queue_list.addItem(row)

    def _on_position(self, position: int) -> None:
        if self._closing:
            return
        if not self.progress.isSliderDown():
            self.progress.setValue(position)
        self.current_time.setText(self._format_time(position // 1000))

    def _on_duration(self, duration: int) -> None:
        if self._closing:
            return
        self.progress.setRange(0, max(0, duration))
        self.total_time.setText(self._format_time(duration // 1000))

    def _on_playback_state(self, state: object) -> None:
        if self._closing:
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            icon = QStyle.StandardPixmap.SP_MediaPause
            name = "Pausar"
        else:
            icon = QStyle.StandardPixmap.SP_MediaPlay
            name = "Reproducir"
        self.play_button.setIcon(self.style().standardIcon(icon))
        self.play_button.setAccessibleName(name)

    def _on_playback_error(self, message: str) -> None:
        if not self._closing:
            self.statusBar().showMessage(f"Error de audio: {message}", 10000)

    def _on_stream_failure(self, message: str) -> None:
        if not self._closing:
            self.statusBar().showMessage(
                f"No se pudo transmitir desde Jellyfin: {message}",
                12000,
            )

    def _cache_directory(self) -> Path:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.CacheLocation
        )
        return Path(location) if location else Path.home() / ".cache" / "ituna"

    @staticmethod
    def _favorites_path() -> Path:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppConfigLocation
        )
        return (
            Path(location) / "favorites.json"
            if location
            else Path.home() / ".config" / "ituna" / "favorites.json"
        )

    @staticmethod
    def _downloads_path() -> Path:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation
        )
        return (
            Path(location) / "downloads.json"
            if location
            else Path.home() / ".local" / "share" / "ituna" / "downloads.json"
        )

    @staticmethod
    def _config_directory() -> Path:
        location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppConfigLocation
        )
        return (
            Path(location)
            if location
            else Path.home() / ".config" / "ituna"
        )

    @staticmethod
    def _format_time(seconds: int) -> str:
        minutes, remainder = divmod(max(0, seconds), 60)
        return f"{minutes}:{remainder:02d}"

    def closeEvent(self, event) -> None:
        if self._close_ready:
            super().closeEvent(event)
            return
        if not self._closing:
            self._begin_shutdown()
        if self._has_active_background_work():
            event.ignore()
            if not self._shutdown_timer.isActive():
                self._shutdown_timer.start()
            return
        self._shutdown_timer.stop()
        self._close_ready = True
        super().closeEvent(event)

    def _begin_shutdown(self) -> None:
        self._closing = True
        self.setEnabled(False)
        self._search_timer.stop()
        self._artwork_timer.stop()
        self._device_refresh_pending = False
        self._pending_rescans.clear()
        self._device_monitor.stop()
        self._stream_proxy.close()
        for watcher in self._watchers.values():
            watcher.stop()
        self.playback.player.stop()
        active_workers = [
            *self._scan_workers.values(),
            *self._download_workers.values(),
            *self._export_workers.values(),
        ]
        if self._device_worker is not None:
            active_workers.append(self._device_worker)
        for worker in active_workers:
            worker.requestInterruption()
        for task in self._art_tasks:
            task.cancel()

    def _has_active_background_work(self) -> bool:
        workers = [
            *self._scan_workers.values(),
            *self._download_workers.values(),
            *self._export_workers.values(),
        ]
        if self._device_worker is not None:
            workers.append(self._device_worker)
        return any(worker.isRunning() for worker in workers) or bool(
            self._art_pool.activeThreadCount()
        ) or bool(self._art_tasks)

    def _finish_shutdown(self) -> None:
        if self._has_active_background_work():
            return
        self._shutdown_timer.stop()
        self._close_ready = True
        QTimer.singleShot(0, self.close)

