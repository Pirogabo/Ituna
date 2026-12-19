from __future__ import annotations

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal


class LocalLibraryWatcher(QObject):
    rescan_requested = Signal()
    warning = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._schedule_rescan)
        self._watcher.fileChanged.connect(self._schedule_rescan)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(500)
        self._debounce.timeout.connect(self.rescan_requested)
        self._stopped = False

    def update_paths(self, paths: tuple[str, ...]) -> None:
        current_paths = self._watcher.files() + self._watcher.directories()
        if current_paths:
            self._watcher.removePaths(current_paths)
        watch_paths = tuple(dict.fromkeys(path for path in paths if path))
        if not watch_paths:
            self._stopped = True
            self._debounce.stop()
            return
        self._stopped = False
        failures = self._watcher.addPaths(list(watch_paths))
        if failures:
            self.warning.emit(
                f"No se pudieron vigilar {len(failures)} rutas; "
                "la biblioteca podría no actualizarse automáticamente."
            )

    def stop(self) -> None:
        self._stopped = True
        self._debounce.stop()
        current_paths = self._watcher.files() + self._watcher.directories()
        if current_paths:
            self._watcher.removePaths(current_paths)

    def _schedule_rescan(self, _path: str) -> None:
        if not self._stopped:
            self._debounce.start()
