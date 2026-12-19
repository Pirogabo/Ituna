from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ituna.devices.models import ConnectionState, DeviceInfo


class SyncReviewPage(QWidget):
    prepare_requested = Signal(str, object)
    execute_requested = Signal(str)
    virtual_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._playlists: dict[str, object] = {}
        self._plan = None
        self._virtual_targets: dict[str, str] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Sync Review")
        title.setStyleSheet("font-size: 22px; font-weight: 650;")
        layout.addWidget(title)
        explanation = QLabel(
            "Previsualiza qué cambiaría antes de sincronizar. La comparación de "
            "bibliotecas y cualquier operación de escritura aún no están implementadas."
        )
        explanation.setWordWrap(True)
        explanation.setObjectName("syncReviewExplanation")
        layout.addWidget(explanation)

        selectors = QFormLayout()
        self.source_selector = QComboBox()
        self.source_selector.setAccessibleName("Fuente musical para revisar")
        self.device_selector = QComboBox()
        self.device_selector.setAccessibleName("Dispositivo para revisar")
        selectors.addRow("Fuente musical:", self.source_selector)
        selectors.addRow("Dispositivo conectado:", self.device_selector)
        layout.addLayout(selectors)

        self.playlist_selector = QListWidget()
        self.playlist_selector.setAccessibleName("Playlists a sincronizar")
        self.playlist_selector.setMaximumHeight(180)
        layout.addWidget(QLabel("Playlists seleccionadas"))
        layout.addWidget(self.playlist_selector)

        actions = QHBoxLayout()
        self.prepare_button = QPushButton("Preparar revisión")
        actions.addWidget(self.prepare_button)
        self.virtual_button = QPushButton("Crear destino virtual…")
        actions.addWidget(self.virtual_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.prepare_button.clicked.connect(self._emit_prepare)
        self.virtual_button.clicked.connect(self.virtual_requested)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.status)
        self.changes = QTableWidget(0, 5)
        self.changes.setHorizontalHeaderLabels(
            ("Tipo", "Playlist", "Canción", "Estado", "Detalle")
        )
        self.changes.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.changes.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.changes.setAlternatingRowColors(True)
        self.changes.setAccessibleName("Cambios propuestos para revisión")
        layout.addWidget(self.changes, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.apply_button = QPushButton("Confirmar sincronización")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._emit_execute)
        footer.addWidget(self.apply_button)
        self.apply_available = QLabel(
            "La escritura en dispositivos no está implementada."
        )
        self.apply_available.setWordWrap(True)
        footer.addWidget(self.apply_available)
        layout.addLayout(footer)
        self.device_selector.currentIndexChanged.connect(self._update_status)

    def set_sources(self, sources: tuple[tuple[str, str], ...]) -> None:
        current_source = self.source_selector.currentData()
        self.source_selector.clear()
        for source_id, name in sources:
            self.source_selector.addItem(name, source_id)
        index = self.source_selector.findData(current_source)
        if index >= 0:
            self.source_selector.setCurrentIndex(index)

    def add_virtual_target(self, target_id: str, name: str) -> None:
        self._virtual_targets[target_id] = name
        if self.device_selector.findData(target_id) < 0:
            self.device_selector.addItem(name, target_id)
        self.device_selector.setCurrentIndex(
            self.device_selector.findData(target_id)
        )

    def set_devices(self, devices: tuple[DeviceInfo, ...]) -> None:
        current_id = self.device_selector.currentData()
        self.device_selector.clear()
        for device in devices:
            if device.state == ConnectionState.DISCONNECTED:
                continue
            name = device.name or device.model or "Dispositivo"
            self.device_selector.addItem(name, device.id)
        for target_id, name in self._virtual_targets.items():
            self.device_selector.addItem(name, target_id)
        index = self.device_selector.findData(current_id)
        if index >= 0:
            self.device_selector.setCurrentIndex(index)
        self._update_status()

    def set_playlists(self, playlists: tuple[object, ...]) -> None:
        selected = {
            item.data(Qt.ItemDataRole.UserRole)
            for item in (
                self.playlist_selector.item(index)
                for index in range(self.playlist_selector.count())
            )
            if item.checkState() == Qt.CheckState.Checked
        }
        self._playlists = {
            playlist.id: playlist
            for playlist in playlists
        }
        self.playlist_selector.clear()
        for playlist in sorted(
            playlists,
            key=lambda item: getattr(item, "name", "").casefold(),
        ):
            row = QListWidgetItem(
                f"{playlist.name} · {len(playlist.track_ids)} canciones"
            )
            row.setData(Qt.ItemDataRole.UserRole, playlist.id)
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(
                Qt.CheckState.Checked
                if playlist.id in selected
                else Qt.CheckState.Unchecked
            )
            self.playlist_selector.addItem(row)
        self._update_status()

    def select_playlist(self, playlist_id: str) -> None:
        for index in range(self.playlist_selector.count()):
            row = self.playlist_selector.item(index)
            row.setCheckState(
                Qt.CheckState.Checked
                if row.data(Qt.ItemDataRole.UserRole) == playlist_id
                else Qt.CheckState.Unchecked
            )

    def set_plan(self, plan: object | None) -> None:
        self._plan = plan
        self.changes.setRowCount(0)
        if plan is None:
            self.status.setText("Preparando revisión…")
            self.apply_button.setEnabled(False)
            self.apply_available.setText(
                "La sincronización real permanece deshabilitada."
            )
            return
        row = 0
        for operation in plan.operations:
            self.changes.insertRow(row)
            values = (
                "Copiar"
                if operation.operation_type.value == "copy-track"
                else "Playlist",
                operation.playlist_id,
                operation.track_id or "—",
                operation.status.value,
                operation.message or "",
            )
            for column, value in enumerate(values):
                item = self.changes.item(row, column)
                if item is None:
                    from PySide6.QtWidgets import QTableWidgetItem
                    item = QTableWidgetItem(str(value))
                    self.changes.setItem(row, column, item)
                else:
                    item.setText(str(value))
            row += 1
        for conflict in plan.conflicts:
            self.changes.insertRow(row)
            values = (
                "Conflicto",
                conflict.playlist_id or "—",
                conflict.track_id or "—",
                conflict.kind,
                conflict.message,
            )
            from PySide6.QtWidgets import QTableWidgetItem
            for column, value in enumerate(values):
                self.changes.setItem(
                    row, column, QTableWidgetItem(str(value))
                )
            row += 1
        if plan.is_ready:
            completed = bool(plan.operations) and all(
                operation.status.value != "pending"
                for operation in plan.operations
            )
            if completed:
                self.status.setText(
                    "Completado. Las operaciones virtuales terminaron."
                )
            else:
                self.status.setText(
                    f"Listo. {len(plan.operations)} operaciones, "
                    f"{plan.required_bytes} bytes necesarios."
                )
            self.apply_available.setText(
                "Disponible solo para destinos virtuales seguros."
                if getattr(plan.target, "writable", False)
                else "La escritura real está deshabilitada."
            )
            self.apply_button.setEnabled(
                not completed
                and getattr(plan.target, "writable", False)
                and getattr(plan.target, "root", None) is not None
            )
        else:
            conflict_count = len(plan.conflicts)
            self.status.setText(
                f"Pendiente de revisión: {conflict_count} conflicto(s). "
                "No se realizarán cambios."
            )
            self.apply_button.setEnabled(False)
            self.apply_available.setText(
                "Corrige o confirma los conflictos antes de continuar."
            )

    def _emit_prepare(self) -> None:
        device_id = self.device_selector.currentData()
        selected = tuple(
            row.data(Qt.ItemDataRole.UserRole)
            for row_index in range(self.playlist_selector.count())
            if (row := self.playlist_selector.item(row_index)).checkState()
            == Qt.CheckState.Checked
        )
        if isinstance(device_id, str) and selected:
            self.prepare_requested.emit(device_id, selected)

    def _emit_execute(self) -> None:
        if self._plan is not None:
            self.execute_requested.emit(self._plan.id)

    def _update_status(self, *_args) -> None:
        if self.device_selector.count() == 0:
            self.status.setText(
                "Conecta un dispositivo compatible para preparar una revisión."
            )
        elif self.source_selector.count() == 0:
            self.status.setText(
                "Añade una fuente musical; todavía no hay una biblioteca que comparar."
            )
        else:
            self.status.setText(
                "La revisión automática todavía no está disponible. "
                "No se ha leído ni modificado contenido del dispositivo."
            )
