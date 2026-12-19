from __future__ import annotations

import re
import shutil
from collections.abc import Callable

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


class UdevEventMonitor(QObject):
    devices_changed = Signal()
    status_changed = Signal(str)
    _event_pattern = re.compile(r"^UDEV\s+\[[^\]]+\]\s+(add|remove|change)\s")

    def __init__(
        self,
        parent: QObject | None = None,
        executable_lookup: Callable[[str], str | None] = shutil.which,
    ) -> None:
        super().__init__(parent)
        self._executable_lookup = executable_lookup
        self._processes: dict[str, QProcess] = {}
        self._output_buffers: dict[str, str] = {}
        self._started_subsystems: set[str] = set()
        self._stopping = False
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(800)
        self._debounce.timeout.connect(self.devices_changed)

    @property
    def available(self) -> bool:
        return bool(self._started_subsystems)

    def start(self) -> None:
        executable = self._executable_lookup("udevadm")
        if executable is None:
            self.status_changed.emit(
                "Monitor udev no disponible; usa «Actualizar detección»."
            )
            return
        for subsystem in ("usb", "block"):
            process = QProcess(self)
            process.readyReadStandardOutput.connect(
                lambda current=process: self._consume_output(current)
            )
            process.started.connect(
                lambda current=subsystem: self._on_started(current)
            )
            process.errorOccurred.connect(
                lambda error, current=subsystem: self._on_error(current, error)
            )
            process.finished.connect(
                lambda _code, _status, current=subsystem: self._on_finished(current)
            )
            self._processes[subsystem] = process
            self._output_buffers[subsystem] = ""
            process.start(
                executable,
                [
                    "monitor",
                    "--udev",
                    f"--subsystem-match={subsystem}",
                ],
            )

    def stop(self) -> None:
        self._stopping = True
        self._debounce.stop()
        for process in self._processes.values():
            if process.state() == QProcess.ProcessState.NotRunning:
                continue
            process.kill()
            process.waitForFinished(500)

    @classmethod
    def contains_device_event(cls, output: str) -> bool:
        return any(cls._event_pattern.match(line) for line in output.splitlines())

    def _consume_output(self, process: QProcess) -> None:
        subsystem = next(
            (
                key
                for key, current in self._processes.items()
                if current is process
            ),
            None,
        )
        if subsystem is None:
            return
        output = self._output_buffers[subsystem] + bytes(
            process.readAllStandardOutput()
        ).decode(
            "utf-8", errors="replace"
        )
        complete_lines = output.splitlines(keepends=True)
        if complete_lines and not complete_lines[-1].endswith(("\n", "\r")):
            self._output_buffers[subsystem] = complete_lines.pop()
        else:
            self._output_buffers[subsystem] = ""
        if self.contains_device_event("".join(complete_lines)):
            self._debounce.start()

    def _on_started(self, subsystem: str) -> None:
        self._started_subsystems.add(subsystem)
        if len(self._started_subsystems) == len(self._processes):
            self.status_changed.emit("Monitor udev activo para USB y volúmenes.")

    def _on_error(self, subsystem: str, error: QProcess.ProcessError) -> None:
        if self._stopping:
            return
        self._started_subsystems.discard(subsystem)
        if error == QProcess.ProcessError.FailedToStart:
            self.status_changed.emit(
                f"No se pudo iniciar el monitor udev ({subsystem}); "
                "la actualización manual sigue disponible."
            )

    def _on_finished(self, subsystem: str) -> None:
        self._started_subsystems.discard(subsystem)
        if not self._stopping:
            self.status_changed.emit(
                f"El monitor udev ({subsystem}) se detuvo; "
                "la actualización manual sigue disponible."
            )

