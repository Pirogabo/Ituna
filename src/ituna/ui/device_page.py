from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ituna.devices.models import (
    ConnectionState,
    DeviceDiscoverySnapshot,
    DeviceInfo,
    DeviceKind,
    InformationConfidence,
)


class DevicePage(QWidget):
    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        title = QLabel("Dispositivos")
        title.setStyleSheet("font-size: 22px; font-weight: 650;")
        heading.addWidget(title)
        heading.addStretch(1)
        self.refresh_button = QPushButton("Actualizar detección")
        self.refresh_button.clicked.connect(self.refresh_requested)
        heading.addWidget(self.refresh_button)
        layout.addLayout(heading)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(5)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.monitor_status = QLabel("Detección automática aún no iniciada.")
        self.monitor_status.setWordWrap(True)
        layout.addWidget(self.monitor_status)
        self.scan_status = QLabel("La detección se iniciará al abrir esta vista.")
        layout.addWidget(self.scan_status)
        self.error_status = QLabel()
        self.error_status.setWordWrap(True)
        self.error_status.setStyleSheet("color: #b42318;")
        self.error_status.hide()
        layout.addWidget(self.error_status)

        content = QHBoxLayout()
        self.empty_state = QLabel("No hay dispositivos detectados.")
        self.empty_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_state.setWordWrap(True)
        self.devices = QListWidget()
        self.devices.setMaximumWidth(360)
        self.devices.currentItemChanged.connect(self._selection_changed)
        content.addWidget(self.empty_state, 1)
        content.addWidget(self.devices, 1)

        self.details_frame = QFrame()
        self.details_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self.details_frame.setMinimumWidth(300)
        details_layout = QVBoxLayout(self.details_frame)
        self.details_title = QLabel("Selecciona un dispositivo")
        self.details_title.setStyleSheet("font-size: 18px; font-weight: 600;")
        details_layout.addWidget(self.details_title)
        self.details_form = QFormLayout()
        self.detail_values: dict[str, QLabel] = {}
        for label in (
            "Tipo",
            "Estado",
            "Fabricante",
            "Modelo",
            "Sistema",
            "Firmware",
            "Capacidad",
            "Espacio usado",
            "Espacio libre",
            "Sistema de archivos",
            "Punto de montaje",
            "Identificación",
            "Última detección",
        ):
            value = QLabel("No disponible")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)
            self.detail_values[label] = value
            self.details_form.addRow(f"{label}:", value)
        details_layout.addLayout(self.details_form)
        self.details_message = QLabel()
        self.details_message.setWordWrap(True)
        details_layout.addWidget(self.details_message)
        details_layout.addStretch(1)
        content.addWidget(self.details_frame, 2)
        layout.addLayout(content, 1)
        self.devices.hide()
        self.details_frame.hide()

    def set_loading(self, loading: bool) -> None:
        self.refresh_button.setEnabled(not loading)
        self.progress.setVisible(loading)
        if loading:
            self.scan_status.setText("Buscando dispositivos…")

    def set_monitor_status(self, message: str) -> None:
        self.monitor_status.setText(message)

    def display_failure(self, message: str) -> None:
        self.scan_status.setText("La detección no se pudo completar.")
        self.error_status.setText(message)
        self.error_status.show()

    def display_snapshot(self, snapshot: DeviceDiscoverySnapshot) -> None:
        selected_id = self._selected_device_id()
        self.devices.clear()
        entries = (*snapshot.devices, *snapshot.disconnected)
        for device in entries:
            state = self._state_label(device.state)
            row = QListWidgetItem(f"{device.name or self._kind_label(device.kind)} · {state}")
            row.setData(Qt.ItemDataRole.UserRole, device)
            self.devices.addItem(row)

        active_count = len(snapshot.devices)
        disconnected_count = len(snapshot.disconnected)
        scan_time = snapshot.detected_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        summary = f"Última detección: {scan_time}. {active_count} dispositivo(s) conectado(s)."
        if snapshot.newly_detected:
            summary += f" {len(snapshot.newly_detected)} nuevo(s)."
        if disconnected_count:
            summary += f" {disconnected_count} desconectado(s) desde la actualización anterior."
        self.scan_status.setText(summary)

        if snapshot.issues:
            self.error_status.setText(
                "\n".join(f"{issue.adapter_id}: {issue.message}" for issue in snapshot.issues)
            )
            self.error_status.show()
        else:
            self.error_status.clear()
            self.error_status.hide()

        self.empty_state.setText(
            "No hay dispositivos conectados."
            if disconnected_count
            else "No hay dispositivos detectados."
        )
        self.empty_state.setVisible(active_count == 0)
        self.devices.setVisible(bool(entries))
        self.details_frame.setVisible(bool(entries))
        selected_row = next(
            (
                self.devices.item(index)
                for index in range(self.devices.count())
                if self.devices.item(index).data(Qt.ItemDataRole.UserRole).id
                == selected_id
            ),
            None,
        )
        if selected_row is None and self.devices.count():
            selected_row = self.devices.item(0)
        self.devices.setCurrentItem(selected_row)
        if selected_row is None:
            self._show_details(None)

    def _selection_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        device = (
            current.data(Qt.ItemDataRole.UserRole)
            if current is not None
            else None
        )
        self._show_details(device if isinstance(device, DeviceInfo) else None)

    def _show_details(self, device: DeviceInfo | None) -> None:
        if device is None:
            self.details_title.setText("Selecciona un dispositivo")
            self.details_message.clear()
            return
        self.details_title.setText(device.name or "Dispositivo")
        model = device.model or "No disponible"
        if device.model_identifier and device.model_identifier != device.model:
            model = (
                f"{model} ({device.model_identifier})"
                if device.model != "No disponible"
                else device.model_identifier
            )
        values = {
            "Tipo": self._kind_label(device.kind),
            "Estado": self._state_label(device.state),
            "Fabricante": device.manufacturer or "No disponible",
            "Modelo": model,
            "Sistema": device.system or "No disponible",
            "Firmware": device.firmware or "No disponible",
            "Capacidad": self._storage_label(
                device.capacity_bytes, device.storage_confidence
            ),
            "Espacio usado": self._storage_label(
                device.used_bytes, device.storage_confidence
            ),
            "Espacio libre": self._storage_label(
                device.free_bytes, device.storage_confidence
            ),
            "Sistema de archivos": device.filesystem or "No disponible",
            "Punto de montaje": device.mount_point or "No disponible",
            "Identificación": self._confidence_label(
                device.identification_confidence
            ),
            "Última detección": device.detected_at.astimezone().strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
        }
        for label, value in values.items():
            self.detail_values[label].setText(value)
        self.details_message.setText(device.detail or "")

    def _selected_device_id(self) -> str | None:
        row = self.devices.currentItem()
        if row is None:
            return None
        device = row.data(Qt.ItemDataRole.UserRole)
        return device.id if isinstance(device, DeviceInfo) else None

    @staticmethod
    def _kind_label(kind: DeviceKind) -> str:
        return {
            DeviceKind.IPOD: "iPod",
            DeviceKind.IOS: "iPhone/iOS",
            DeviceKind.UNKNOWN: "Desconocido",
        }[kind]

    @staticmethod
    def _state_label(state: ConnectionState) -> str:
        return {
            ConnectionState.CONNECTED: "Conectado",
            ConnectionState.PAIRED: "Emparejado",
            ConnectionState.UNPAIRED: "Sin emparejar",
            ConnectionState.INACCESSIBLE: "Inaccesible",
            ConnectionState.DISCONNECTED: "Desconectado",
        }[state]

    @classmethod
    def _storage_label(
        cls, value: int | None, confidence: InformationConfidence
    ) -> str:
        if value is None:
            return "No disponible"
        suffix = " (aproximado)" if confidence == InformationConfidence.APPROXIMATE else ""
        return f"{cls._format_bytes(value)}{suffix}"

    @staticmethod
    def _confidence_label(confidence: InformationConfidence) -> str:
        return {
            InformationConfidence.CONFIRMED: "Confirmada",
            InformationConfidence.APPROXIMATE: "Aproximada",
            InformationConfidence.UNAVAILABLE: "No disponible",
        }[confidence]

    @staticmethod
    def _format_bytes(value: int) -> str:
        amount = float(value)
        for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
            if amount < 1024 or unit == "TiB":
                return f"{amount:.1f} {unit}" if unit != "B" else f"{value} B"
            amount /= 1024
        return f"{amount:.1f} TiB"
