from __future__ import annotations

import json
import os
import threading
import time
import unittest
from concurrent.futures import CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QDialog

from ituna.ui.connect_dialog import ConnectDialog


class _AuthenticationHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        time.sleep(0.1)
        payload = {
            "ServerName": "Dialog Test",
            "Id": "dialog-server",
            "Version": "10.10.0",
        }
        self._respond(payload)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self._respond(
            {
                "AccessToken": "dialog-token",
                "User": {"Id": "dialog-user", "Name": body["Username"]},
            }
        )

    def _respond(self, payload: dict[str, str | dict[str, str]]) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class ConnectDialogIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _AuthenticationHandler)
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.server_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join()

    def test_authentication_runs_off_gui_thread_and_clears_password(self) -> None:
        dialog = ConnectDialog()
        dialog.server.setText(self.server_url)
        dialog.username.setText("alice")
        dialog.password.setText("secret")
        loop = QEventLoop()
        dialog._connect()
        worker = dialog._worker
        self.assertIsNotNone(worker)
        assert worker is not None
        self.assertTrue(worker.isRunning())
        worker.finished.connect(loop.quit)
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.app.processEvents()

        self.assertIsNotNone(dialog.session)
        self.assertEqual(dialog.session.username, "alice")
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.password.text(), "")
        self.assertIsNone(dialog._worker)
        dialog.deleteLater()

    def test_cancelled_authentication_closes_without_waiting_in_the_gui(self) -> None:
        authentication_started = threading.Event()

        class CancellableClient:
            def __init__(self, _server_url: str) -> None:
                pass

            def authenticate(self, _username, _password, *, cancelled):
                authentication_started.set()
                while not cancelled():
                    time.sleep(0.005)
                raise CancelledError()

        dialog = ConnectDialog()
        dialog.password.setText("do-not-retain")
        loop = QEventLoop()
        with patch("ituna.ui.connect_dialog.JellyfinClient", CancellableClient):
            dialog._connect()
            worker = dialog._worker
            self.assertIsNotNone(worker)
            assert worker is not None
            self.assertTrue(authentication_started.wait(1))
            worker.finished.connect(loop.quit)
            started = time.monotonic()
            dialog.reject()
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertTrue(dialog._close_requested)
            QTimer.singleShot(3000, loop.quit)
            loop.exec()
            self.app.processEvents()

        self.assertIsNone(dialog._worker)
        self.assertEqual(dialog.password.text(), "")
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
