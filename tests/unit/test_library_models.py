from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (
    QPersistentModelIndex,
    QRect,
    QSize,
    Qt,
    qInstallMessageHandler,
)
from PySide6.QtGui import QImage, QPainter, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track
from ituna.ui.library_models import (
    AlbumGridDelegate,
    InitialsGridDelegate,
    PlaylistGridDelegate,
    TrackTableModel,
)


class TrackTableModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_exposes_track_metadata_and_sorts_without_losing_track_identity(self) -> None:
        artist = Artist("artist", "Artist Name")
        album = Album("album", "Album Name", (artist.id,))
        first = Track(
            "track:first",
            "Beta",
            (artist.id,),
            album.id,
            125,
            "source",
            "item-first",
            "audio/flac",
            format="flac",
        )
        second = Track(
            "track:second",
            "Alpha",
            (artist.id,),
            album.id,
            65,
            "source",
            "item-second",
            "audio/mp3",
            format="mp3",
        )
        model = TrackTableModel()
        model.set_tracks(
            (first, second),
            LibrarySnapshot(artists=(artist,), albums=(album,)),
        )
        persistent_index = QPersistentModelIndex(model.index(0, 0))

        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.columnCount(), 5)
        self.assertEqual(model.data(model.index(0, 0)), "Beta")
        self.assertEqual(model.data(model.index(0, 1)), "Artist Name")
        self.assertEqual(model.data(model.index(0, 2)), "Album Name")
        self.assertEqual(model.data(model.index(0, 3)), "2:05")
        self.assertEqual(
            model.data(model.index(0, 0), Qt.ItemDataRole.UserRole), first
        )

        model.sort(0, Qt.SortOrder.AscendingOrder)

        self.assertEqual(model.track_at(0), second)
        self.assertEqual(model.track_at(1), first)
        self.assertEqual(persistent_index.data(), "Beta")
        self.assertEqual(persistent_index.row(), 1)

    def test_grid_delegates_paint_every_selection_and_focus_state_safely(self) -> None:
        artist = Artist("artist", "The Test Artist")
        album = Album("album", "Test Album", (artist.id,))
        playlist = Playlist("playlist", "Test Playlist", ("track",), "source")
        models: tuple[tuple[object, QStandardItemModel], ...] = ()
        prepared = []
        for item_data, display in (
            (album, "Test Album\nThe Test Artist"),
            (artist, "The Test Artist"),
            (playlist, "Test Playlist"),
        ):
            model = QStandardItemModel()
            item = QStandardItem(display)
            item.setData(item_data, Qt.ItemDataRole.UserRole)
            model.appendRow(item)
            prepared.append((item_data, model))
        delegates = (
            (AlbumGridDelegate(), prepared[0][1]),
            (InitialsGridDelegate(), prepared[1][1]),
            (PlaylistGridDelegate(), prepared[2][1]),
        )
        states = (
            QStyle.StateFlag.State_Enabled,
            QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Selected,
            QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_HasFocus,
            QStyle.StateFlag.State_Enabled
            | QStyle.StateFlag.State_Selected
            | QStyle.StateFlag.State_HasFocus,
        )
        messages: list[str] = []
        previous_handler = qInstallMessageHandler(
            lambda _kind, _context, message: messages.append(message)
        )
        try:
            for delegate, model in delegates:
                index = model.index(0, 0)
                for state in states:
                    image = QImage(
                        QSize(240, 280),
                        QImage.Format.Format_ARGB32_Premultiplied,
                    )
                    image.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(image)
                    option = QStyleOptionViewItem()
                    option.rect = QRect(0, 0, 240, 280)
                    option.state = state
                    delegate.paint(painter, option, index)
                    painter.end()
                    self.assertFalse(image.isNull())
        finally:
            qInstallMessageHandler(previous_handler)

        self.assertFalse(
            any("Painter ended with" in message for message in messages),
            messages,
        )


if __name__ == "__main__":
    unittest.main()
