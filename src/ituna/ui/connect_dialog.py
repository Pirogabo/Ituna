from __future__ import annotations

from concurrent.futures import CancelledError

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from ituna.sources.jellyfin.client import JellyfinClient, JellyfinError, JellyfinSession
from ituna.storage.credentials import CredentialStoreError, KeyringCredentialStore


class _ConnectionWorker(QThread):
    connected = Signal(object, str)
    failed = Signal(str)

    def __init__(
        self,
        server_url: str,
        username: str,
        password: str,
        remember_token: bool,
    ) -> None:
        super().__init__()
        self._server_url = server_url
        self._username = username
        self._password = password
        self._remember_token = remember_token

    def run(self) -> None:
        try:
            session = JellyfinClient(self._server_url).authenticate(
                self._username,
                self._password,
                cancelled=self.isInterruptionRequested,
            )
        except CancelledError:
            return
        except (JellyfinError, ValueError) as error:
            self.failed.emit(str(error))
            return
        finally:
            self._password = ""

        if self.isInterruptionRequested():
            return
        message = f"Conectado a {session.server.server_name or self._server_url}"
        if self._remember_token:
            try:
                KeyringCredentialStore().store_access_token(
                    session.server.server_id, session.user_id, session.access_token
                )
            except CredentialStoreError as error:
                message = f"{message}. No se pudo guardar el token: {error}"
        self.connected.emit(session, message)


class ConnectDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Conectar con Jellyfin")
        self.setMinimumWidth(420)
        self.session: JellyfinSession | None = None
        self._worker: _ConnectionWorker | None = None
        self._close_requested = False

        self.server = QLineEdit("http://localhost:8096")
        self.server.setPlaceholderText("https://jellyfin.example")
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.remember = QCheckBox("Guardar el token en el llavero del escritorio")
        self.status = QLabel(
            "La contraseña solo se usa para iniciar sesión. Usa HTTPS en servidores remotos."
        )
        self.status.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Servidor", self.server)
        form.addRow("Usuario", self.username)
        form.addRow("Contraseña", self.password)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        self.connect_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.connect_button.setText("Conectar")
        buttons.accepted.connect(self._connect)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.remember)
        layout.addWidget(self.status)
        layout.addWidget(buttons)

    def _connect(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._close_requested = False
        self.status.setText("Conectando y autenticando…")
        self.connect_button.setEnabled(False)
        self._worker = _ConnectionWorker(
            self.server.text(),
            self.username.text(),
            self.password.text(),
            self.remember.isChecked(),
        )
        self._worker.connected.connect(self._on_connected)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._on_worker_finished)
        self.cancel_button.setEnabled(True)
        self._worker.start()

    def _on_connected(self, session: JellyfinSession, message: str) -> None:
        if self._close_requested:
            return
        self.session = session
        self.status.setText(message)

    def _on_failed(self, message: str) -> None:
        if self._close_requested:
            return
        self.status.setText(message)

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        self.password.clear()
        if worker is not None:
            worker.deleteLater()
        if self._close_requested:
            self.session = None
            super().reject()
            return
        self.cancel_button.setEnabled(True)
        if self.session is not None:
            self.accept()
        else:
            self.connect_button.setEnabled(True)

    def reject(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._request_cancel()
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._request_cancel()
            event.ignore()
            return
        super().closeEvent(event)

    def _request_cancel(self) -> None:
        worker = self._worker
        if worker is None:
            return
        self._close_requested = True
        self.status.setText("Cancelando conexión…")
        self.connect_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        worker.requestInterruption()

