from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


if __name__ == "__main__":
    unittest.main()
