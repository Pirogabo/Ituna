from __future__ import annotations

import os
from dataclasses import replace
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QItemSelectionModel,
    QObject,
    QSize,
    Signal,
)
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QPushButton, QSplitter

from ituna.devices.discovery import DeviceDiscoveryService
from ituna.devices.models import ConnectionState, DeviceInfo, DeviceKind
from ituna.devices.registry import DeviceAdapterRegistry
from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track
from ituna.media.player import PlaybackController
from ituna.sources.jellyfin.adapter import JellyfinSource
from ituna.sources.jellyfin.client import (
    JellyfinClient,
    JellyfinError,
    JellyfinSession,
    PublicServerInfo,
)
from ituna.storage.favorites import FavoritesStore
from ituna.storage.downloads import DownloadsStore
from ituna.storage.playlists import PlaylistStore
from ituna.ui.library_models import AlbumGridView
from ituna.ui.main_window import MainWindow
from ituna.ui.main_window import _ArtworkTask, _PermanentDownloadWorker


class _Monitor(QObject):
    devices_changed = Signal()
    status_changed = Signal(str)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class LibraryUiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.store = FavoritesStore(Path(self.temporary.name) / "favorites.json")
        self.downloads_store = DownloadsStore(
            Path(self.temporary.name) / "downloads.json"
        )
        self.window = MainWindow(
            DeviceDiscoveryService(DeviceAdapterRegistry()),
            _Monitor(),
            self.store,
            self.downloads_store,
            PlaylistStore(Path(self.temporary.name) / "playlists.json"),
        )
        self.artist = Artist("artist:one", "Artist One")
        self.album = Album("album:one", "Album One", (self.artist.id,), year=2001)
        self.track = Track(
            "track:one",
            "Track One",
            (self.artist.id,),
            self.album.id,
            125,
            "local",
            "/music/track.flac",
            "audio/flac",
            format="flac",
        )
        self.playlist = Playlist(
            "playlist:one", "Playlist One", (self.track.id,), "local"
        )
        self.window.catalog.replace_source(
            "local",
            LibrarySnapshot(
                artists=(self.artist,),
                albums=(self.album,),
                tracks=(self.track,),
                playlists=(self.playlist,),
            ),
        )
        self.window._refresh_views()
        self.window.playback.play_queue = Mock()

    def tearDown(self) -> None:
        self.window.close()
        deadline = time.monotonic() + 2
        while not self.window._close_ready and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_persistent_player_is_above_resizable_workspace(self) -> None:
        root_layout = self.window.centralWidget().layout()

        self.assertEqual(root_layout.itemAt(0).widget().objectName(), "topToolbar")
        self.assertEqual(root_layout.itemAt(1).widget().objectName(), "playbackBar")
        self.assertIsInstance(root_layout.itemAt(2).widget(), QSplitter)
        self.assertIsInstance(self.window._content_splitter, QSplitter)
        self.assertFalse(self.window.queue_button.isChecked())

        self.window.show()
        self.app.processEvents()
        self.window.queue_button.click()
        self.assertTrue(self.window._queue_panel.isVisible())
        self.assertFalse(self.window._queue_panel.isHidden())
        self.assertEqual(self.window._content_splitter.count(), 2)

    def test_album_grid_preserves_square_tiles_and_full_image_aspect_ratio(self) -> None:
        grid = AlbumGridView()
        grid.resize(400, 500)
        grid.show()
        self.app.processEvents()
        narrow_grid = grid.gridSize()
        narrow_columns = grid.viewport().width() // narrow_grid.width()
        grid.resize(800, 500)
        self.app.processEvents()
        wide_grid = grid.gridSize()
        wide_columns = grid.viewport().width() // wide_grid.width()

        self.assertGreaterEqual(narrow_grid.width(), 156)
        self.assertGreater(wide_columns, narrow_columns)
        self.assertEqual(narrow_grid.height(), wide_grid.height())
        self.assertFalse(self.window.windowIcon().isNull())
        grid.close()
        grid.deleteLater()

        for original_size, expected_size in (
            (QSize(1200, 400), QSize(512, 170)),
            (QSize(400, 1200), QSize(170, 512)),
        ):
            source = QImage(original_size, QImage.Format.Format_RGB32)
            source.fill(0xFF336699)
            encoded = QByteArray()
            buffer = QBuffer(encoded)
            self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
            self.assertTrue(source.save(buffer, "PNG"))
            buffer.close()
            decoded, error = _ArtworkTask._decode(bytes(encoded))

            self.assertIsNone(error)
            self.assertIsNotNone(decoded)
            self.assertEqual(decoded.size(), expected_size)

    def test_selecting_album_or_playlist_inspects_without_playing(self) -> None:
        album_row = self.window.album_list.item(0)
        self.window.album_list.setCurrentItem(album_row)
        self.assertEqual(self.window._album_page.currentIndex(), 1)
        self.assertEqual(self.window.album_detail_title.text(), self.album.title)
        self.assertEqual(self.window.album_tracks_model.tracks, (self.track,))
        self.window.playback.play_queue.assert_not_called()
        self.window.album_list.itemDoubleClicked.emit(album_row)
        self.window.playback.play_queue.assert_called_once_with((self.track,))

        back = self.window._album_page.findChild(QPushButton, "detailBackButton")
        self.assertIsNotNone(back)
        back.click()
        self.assertEqual(self.window._album_page.currentIndex(), 0)
        self.assertIsNone(self.window.album_list.currentItem())
        self.window.album_list.setCurrentItem(album_row)
        self.assertEqual(self.window._album_page.currentIndex(), 1)

        self.window.playback.play_queue.reset_mock()
        playlist_row = self.window.playlist_list.item(0)
        self.window.playlist_list.setCurrentItem(playlist_row)
        self.assertEqual(self.window._playlist_page.currentIndex(), 1)
        self.assertEqual(self.window.playlist_tracks_model.tracks, (self.track,))
        self.assertEqual(self.window.playback.play_queue.call_count, 0)
        self.window.playlist_list.itemDoubleClicked.emit(playlist_row)
        self.window.playback.play_queue.assert_called_once_with((self.track,))

    def test_album_track_table_uses_the_available_width(self) -> None:
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.window.album_list.setCurrentRow(0)
        self.app.processEvents()

        header = self.window.album_tracks_table.horizontalHeader()
        widths = [
            header.sectionSize(column)
            for column in range(self.window.album_tracks_model.columnCount())
        ]
        self.assertTrue(
            all(width > 100 for width in widths),
            (widths, header.length(), self.window.album_tracks_table.width()),
        )
        self.assertEqual(sum(widths), header.length())

    def test_persistent_player_controls_forward_to_playback_controller(self) -> None:
        self.window.playback.previous_track = Mock()
        self.window.playback.toggle_play_pause = Mock()
        self.window.playback.next_track = Mock()
        self.window.playback.seek = Mock()
        self.window.playback.set_volume = Mock()

        self.window.previous_button.click()
        self.window.play_button.click()
        self.window.next_button.click()
        self.window.progress.sliderMoved.emit(4200)
        self.window.volume.setValue(30)

        self.window.playback.previous_track.assert_called_once_with()
        self.window.playback.toggle_play_pause.assert_called_once_with()
        self.window.playback.next_track.assert_called_once_with()
        self.window.playback.seek.assert_called_once_with(4200)
        self.window.playback.set_volume.assert_called_once_with(30)

    def test_navigation_keeps_the_current_playback_queue(self) -> None:
        PlaybackController.play_queue(self.window.playback, (self.track,))
        self.window._select_page(1)
        self.window._select_page(2)

        self.assertEqual(self.window.playback.current_track, self.track)
        self.assertEqual(self.window.playback.queue, (self.track,))

    def test_sidebar_collapses_to_icon_navigation_and_scrolls_at_1280(self) -> None:
        self.window.resize(1280, 800)
        self.window.show()
        self.app.processEvents()
        self.assertEqual(len(self.window.sidebar.navigation_buttons), 9)

        self.window.sidebar_toggle.click()
        self.app.processEvents()
        self.assertTrue(self.window.sidebar.is_collapsed)
        self.assertLessEqual(self.window.sidebar.width(), 72)
        for button, name in zip(
            self.window.sidebar.navigation_buttons,
            self.window.sidebar.page_names,
        ):
            self.assertEqual(button.text(), "")
            self.assertEqual(button.toolTip(), name)
            self.assertFalse(button.icon().isNull())

        self.window.sidebar_toggle.click()
        self.app.processEvents()
        self.assertFalse(self.window.sidebar.is_collapsed)
        self.assertGreaterEqual(self.window.sidebar.width(), 208)
        self.assertTrue(self.window.sidebar.navigation_buttons[-1].text())

    def test_local_playlist_crud_and_context_add_track(self) -> None:
        with (
            patch(
                "ituna.ui.main_window.QInputDialog.getText",
                return_value=("Favoritas", True),
            ),
        ):
            self.window._create_playlist()

        self.assertEqual(len(self.window._local_playlists), 1)
        playlist = self.window._local_playlists[0]
        self.assertEqual(playlist.name, "Favoritas")

        renamed = self.window._playlist_store.rename(playlist, "Favoritas 2026")
        self.window._local_playlists = [renamed]
        self.assertTrue(self.window._save_local_playlists())
        self.window._refresh_views()
        self.assertEqual(self.window._local_playlists[0].name, "Favoritas 2026")

        updated = self.window._playlist_store.replace_tracks(
            renamed, (self.track.id,)
        )
        self.window._local_playlists = [updated]
        self.assertTrue(self.window._save_local_playlists())
        self.assertEqual(self.window._local_playlists[0].track_ids, (self.track.id,))

    def test_virtual_sync_review_creates_no_real_device_change(self) -> None:
        with tempfile.TemporaryDirectory() as virtual_directory:
            self.window._create_virtual_sync_target = Mock()
            target = __import__(
                "ituna.application.sync",
                fromlist=["VirtualSyncTarget"],
            ).VirtualSyncTarget(Path(virtual_directory))
            sync_target = target.sync_target()
            self.window._virtual_targets[sync_target.id] = target
            self.window.sync_review_page.add_virtual_target(
                sync_target.id, sync_target.name
            )

            playlist = self.window._playlist_store.create(
                "Prueba",
                (self.track.id,),
            )
            self.window._local_playlists = [playlist]
            self.window._prepare_sync_plan(
                sync_target.id,
                (playlist.id,),
            )
            plan = self.window._sync_plan
            self.assertIsNotNone(plan)
            self.assertTrue(
                any(
                    operation.operation_type.value == "write-playlist"
                    for operation in plan.operations
                )
            )
            self.assertEqual(plan.target.writable, True)

    def test_sync_review_is_read_only_until_comparison_is_implemented(self) -> None:
        self.window.sync_review_page.set_sources((("local", "Carpeta local"),))
        self.window.sync_review_page.set_devices(
            (
                DeviceInfo(
                    id="fixture:device",
                    adapter_id="fixture",
                    kind=DeviceKind.IPOD,
                    state=ConnectionState.CONNECTED,
                    name="Fixture iPod",
                ),
            )
        )

        self.assertEqual(self.window.sync_review_page.source_selector.count(), 1)
        self.assertEqual(self.window.sync_review_page.device_selector.count(), 1)
        self.assertEqual(self.window.sync_review_page.changes.rowCount(), 0)
        self.assertFalse(self.window.sync_review_page.apply_button.isEnabled())
        self.assertIn(
            "todavía no está disponible",
            self.window.sync_review_page.status.text(),
        )

    def test_global_search_and_source_selector_filter_library_results(self) -> None:
        remote_track = Track(
            "track:remote",
            "Remote Track",
            (),
            None,
            90,
            "remote",
            "remote-item",
            "audio/mp3",
        )
        self.window.catalog.replace_source(
            "remote", LibrarySnapshot(tracks=(remote_track,))
        )
        self.window._sources.update({"local": object(), "remote": object()})
        self.window._source_names.update({"local": "Local", "remote": "Remote"})
        self.window._update_source_label()
        self.window.source_selector.setCurrentIndex(
            self.window.source_selector.findData("remote")
        )

        self.assertEqual(self.window.song_model.tracks, (remote_track,))
        self.window.source_selector.setCurrentIndex(0)
        self.window.search_field.setText("Playlist One")
        self.window._apply_search()

        self.assertEqual(self.window._page_stack.currentIndex(), 3)
        self.assertEqual(self.window.song_model.tracks, (self.track,))

    def test_jellyfin_playback_streams_without_starting_a_full_download(self) -> None:
        source = JellyfinSource(
            JellyfinClient("http://jellyfin.test"),
            JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            ),
            Path(self.temporary.name),
        )
        track = replace(
            self.track,
            id=f"{source.source_id}:track:song",
            source_id=source.source_id,
            source_item_id="song",
            location=None,
        )
        self.window._sources[source.source_id] = source
        self.window.playback.play_stream_url = Mock()

        self.window._stream_for_playback(track)

        self.window.playback.play_stream_url.assert_called_once()
        args = self.window.playback.play_stream_url.call_args.args
        self.assertEqual(args[0], track.id)
        self.assertTrue(args[1].startswith("http://127.0.0.1:"))
        self.assertEqual(self.window._download_workers, {})

    def test_permanent_download_requires_explicit_action_and_is_listed(self) -> None:
        source = JellyfinSource(
            JellyfinClient("http://jellyfin.test"),
            JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            ),
            Path(self.temporary.name),
        )
        track = replace(
            self.track,
            id=f"{source.source_id}:track:song",
            source_id=source.source_id,
            source_item_id="song",
            location=None,
        )

        def download(
            _track: Track,
            destination: Path,
            *,
            cancelled=None,
            progress=None,
        ) -> None:
            destination.write_bytes(b"permanent copy")
            if progress is not None:
                progress(15, 15)

        source.download_track = download
        self.window._sources[source.source_id] = source
        self.window.catalog.replace_source(
            source.source_id,
            LibrarySnapshot(
                artists=(self.artist,),
                albums=(self.album,),
                tracks=(track,),
            ),
        )
        self.window._refresh_views()
        self.window._select_page(3)
        row = next(
            index
            for index, candidate in enumerate(self.window.song_model.tracks)
            if candidate.id == track.id
        )
        index = self.window.song_model.index(row, 0)
        self.window.song_list.setCurrentIndex(index)
        self.window.song_list.selectionModel().select(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        destination = Path(self.temporary.name) / "saved track.flac"
        self.assertTrue(self.window.download_selected_button.isEnabled())
        self.window.playback.play_stream_url = Mock()
        self.assertEqual(self.downloads_store.load(), {})

        with patch(
            "ituna.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(destination), ""),
        ):
            self.window.download_selected_button.click()

        deadline = time.monotonic() + 2
        while (
            track.id not in self.downloads_store.load()
            and time.monotonic() < deadline
        ):
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()

        self.assertEqual(self.downloads_store.load(), {track.id: destination})
        self.assertEqual(destination.read_bytes(), b"permanent copy")
        self.assertEqual(self.window.downloads_model.tracks[0].location, str(destination))
        self.assertFalse(self.window.download_selected_button.isEnabled())
        self.window.playback.play_stream_url.assert_not_called()

    def test_download_action_explains_local_and_jellyfin_availability(self) -> None:
        local_track = replace(
            self.track,
            location=str(Path(self.temporary.name) / "local.flac"),
        )
        self.window.catalog.replace_source(
            "local",
            LibrarySnapshot(tracks=(local_track,)),
        )
        self.window._refresh_views()
        self.window._select_page(3)
        local_index = next(
            self.window.song_model.index(row, 0)
            for row, track in enumerate(self.window.song_model.tracks)
            if track.id == local_track.id
        )
        self.window.song_list.setCurrentIndex(local_index)
        self.assertFalse(self.window.download_selected_button.isEnabled())
        self.assertEqual(self.window.download_selected_button.text(), "Archivo local")
        self.assertIn("ya está en el equipo", self.window.download_selected_button.toolTip())

        source = JellyfinSource(
            JellyfinClient("http://jellyfin.test"),
            JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            ),
            Path(self.temporary.name),
        )
        remote_track = replace(
            self.track,
            id=f"{source.source_id}:track:remote",
            source_id=source.source_id,
            source_item_id="remote",
            location=None,
        )
        self.window._sources[source.source_id] = source
        self.window.catalog.replace_source(
            source.source_id,
            LibrarySnapshot(tracks=(remote_track,)),
        )
        self.window._refresh_views()
        remote_index = next(
            self.window.song_model.index(row, 0)
            for row, track in enumerate(self.window.song_model.tracks)
            if track.id == remote_track.id
        )
        self.window.song_list.setCurrentIndex(remote_index)
        self.assertTrue(self.window.download_selected_button.isEnabled())
        self.assertEqual(
            self.window.download_selected_button.text(),
            "Guardar permanentemente…",
        )
        self.assertIn("caché temporal", self.window.download_selected_button.toolTip())

    def test_http_403_status_distinguishes_proxy_from_permissions(self) -> None:
        proxy_message = _PermanentDownloadWorker._explain_error(
            JellyfinError(
                "A proxy blocked the request (HTTP 403)",
                status_code=403,
                response_source="cloudflare",
                kind="proxy",
            )
        )
        self.window._on_media_download_failed(self.track.id, proxy_message)
        self.assertIn("proxy/WAF", self.window.statusBar().currentMessage())
        self.assertIn("no intentará eludirlo", self.window.statusBar().currentMessage())

        permission_message = _PermanentDownloadWorker._explain_error(
            JellyfinError("Forbidden", status_code=403, kind="permission")
        )
        self.window._on_media_download_failed(self.track.id, permission_message)
        self.assertIn("Permisos", self.window.statusBar().currentMessage())
        self.assertNotIn("proxy/WAF", self.window.statusBar().currentMessage())

    def test_download_cancel_shows_progress_and_does_not_register_partial_file(self) -> None:
        source = JellyfinSource(
            JellyfinClient("http://jellyfin.test"),
            JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            ),
            Path(self.temporary.name),
        )
        track = replace(
            self.track,
            id=f"{source.source_id}:track:cancel",
            source_id=source.source_id,
            source_item_id="cancel",
            location=None,
        )
        started = threading.Event()

        def wait_until_cancelled(
            _track: Track,
            _destination: Path,
            *,
            cancelled=None,
            progress=None,
        ) -> None:
            if progress is not None:
                progress(3, 10)
            started.set()
            while cancelled is not None and not cancelled():
                time.sleep(0.005)
            from concurrent.futures import CancelledError

            raise CancelledError()

        source.download_track = wait_until_cancelled
        self.window._sources[source.source_id] = source
        self.window.catalog.replace_source(
            source.source_id,
            LibrarySnapshot(
                artists=(self.artist,),
                albums=(self.album,),
                tracks=(track,),
            ),
        )
        self.window._refresh_views()
        self.window._select_page(3)
        row = next(
            index
            for index, candidate in enumerate(self.window.song_model.tracks)
            if candidate.id == track.id
        )
        self.window.song_list.setCurrentIndex(self.window.song_model.index(row, 0))
        destination = Path(self.temporary.name) / "cancelled.flac"
        self.window.show()
        self.app.processEvents()
        with patch(
            "ituna.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(destination), ""),
        ):
            self.window.download_selected_button.click()
            self.assertTrue(started.wait(1))
            self.app.processEvents()
            self.assertTrue(self.window.download_progress.isVisible())
            self.assertEqual(self.window.download_progress.value(), 30)
            self.window.download_cancel_button.click()

        deadline = time.monotonic() + 2
        while self.window._download_workers and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertEqual(self.downloads_store.load(), {})
        self.assertFalse(destination.exists())
        self.assertIn("Descarga cancelada", self.window.statusBar().currentMessage())

    def test_jellyfin_context_menu_offers_permanent_download(self) -> None:
        source = JellyfinSource(
            JellyfinClient("http://jellyfin.test"),
            JellyfinSession(
                "user",
                "name",
                PublicServerInfo("Test", "server", "10.10"),
                "token",
            ),
            Path(self.temporary.name),
        )
        track = replace(
            self.track,
            id=f"{source.source_id}:track:context",
            source_id=source.source_id,
            source_item_id="context",
            location=None,
        )

        def download(
            _track: Track,
            destination: Path,
            *,
            cancelled=None,
            progress=None,
        ) -> None:
            destination.write_bytes(b"context download")
            if progress is not None:
                progress(16, 16)

        source.download_track = download
        self.window._sources[source.source_id] = source
        self.window.catalog.replace_source(
            source.source_id,
            LibrarySnapshot(tracks=(track,)),
        )
        self.window._refresh_views()
        self.window._select_page(3)
        row = next(
            index
            for index, candidate in enumerate(self.window.song_model.tracks)
            if candidate.id == track.id
        )
        index = self.window.song_model.index(row, 0)
        self.window.song_list.setCurrentIndex(index)
        self.window.show()
        self.app.processEvents()
        point = self.window.song_list.visualRect(index).center()
        destination = Path(self.temporary.name) / "context.flac"
        play_action, download_action, favorite_action = Mock(), Mock(), Mock()
        menu = Mock()
        menu.addAction.side_effect = [play_action, download_action, favorite_action]
        menu.exec.return_value = download_action
        with (
            patch("ituna.ui.main_window.QMenu", return_value=menu),
            patch(
                "ituna.ui.main_window.QFileDialog.getSaveFileName",
                return_value=(str(destination), ""),
            ),
        ):
            self.window._show_track_context_menu(self.window.song_list, point)

        deadline = time.monotonic() + 2
        while track.id not in self.downloads_store.load() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertEqual(self.downloads_store.load(), {track.id: destination})
        self.assertEqual(destination.read_bytes(), b"context download")
        self.assertTrue(download_action.setEnabled.call_args.args[0])
        self.assertIn("caché", download_action.setToolTip.call_args.args[0])

    def test_local_track_can_be_exported_without_appearing_as_a_download(self) -> None:
        source_file = Path(self.temporary.name) / "original.flac"
        source_file.write_bytes(b"already local")
        destination = Path(self.temporary.name) / "export.flac"
        track = replace(self.track, location=str(source_file))

        with patch(
            "ituna.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(destination), ""),
        ):
            self.window._export_local_track(track)

        deadline = time.monotonic() + 2
        while self.window._export_workers and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertEqual(destination.read_bytes(), b"already local")
        self.assertEqual(self.downloads_store.load(), {})

    def test_favorite_action_persists_the_selected_song(self) -> None:
        index = self.window.song_model.index(0, 0)
        self.window.song_list.setCurrentIndex(index)
        self.window.song_list.selectionModel().select(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.assertTrue(self.window.song_favorite_button.isEnabled())
        self.window.song_favorite_button.click()

        self.assertEqual(self.store.load(), frozenset({self.track.id}))
        self.assertEqual(self.window.song_favorite_button.text(), "Quitar de favoritos")


if __name__ == "__main__":
    unittest.main()
