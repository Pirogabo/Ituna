from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QHeaderView,
    QListWidget,
    QMenu,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QTableView,
)

from ituna.domain.models import Album, Artist, LibrarySnapshot, Playlist, Track


_TEXT = QColor("#27384a")
_MUTED = QColor("#687b8f")
_ACCENT = QColor("#b92239")


class AlbumGridDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
            hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
            card = option.rect.adjusted(6, 5, -6, -5)
            fill = QLinearGradient(card.topLeft(), card.bottomLeft())
            fill.setColorAt(0, QColor("#ffffff"))
            fill.setColorAt(1, QColor("#f4f7fa"))
            if selected:
                fill.setColorAt(0, QColor("#edf5fc"))
                fill.setColorAt(1, QColor("#e0ebf6"))
            painter.setBrush(fill)
            painter.setPen(
                QPen(
                    QColor("#9eb7cf" if selected else "#dbe2e9"),
                    1.0,
                )
            )
            painter.drawRoundedRect(card, 8, 8)

            album = index.data(Qt.ItemDataRole.UserRole)
            cover_size = min(164, max(0, card.width() - 28))
            cover_rect = option.rect.adjusted(0, 15, 0, 0)
            cover_rect.setLeft(option.rect.center().x() - cover_size // 2)
            cover_rect.setWidth(cover_size)
            cover_rect.setHeight(cover_size)
            painter.setPen(QPen(QColor("#d5dde5"), 1.0))
            painter.setBrush(QColor("#eaf0f5"))
            painter.drawRoundedRect(cover_rect, 4, 4)

            decoration = index.data(Qt.ItemDataRole.DecorationRole)
            if isinstance(decoration, QIcon) and not decoration.isNull():
                source = decoration.pixmap(QSize(512, 512))
                if not source.isNull():
                    fitted = source.scaled(
                        cover_rect.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    target = fitted.rect()
                    target.moveCenter(cover_rect.center())
                    painter.drawPixmap(target, fitted)
            else:
                self._draw_placeholder(painter, cover_rect)

            lines = index.data(Qt.ItemDataRole.DisplayRole)
            parts = lines.splitlines() if isinstance(lines, str) else []
            title = parts[0] if parts else album.title if isinstance(album, Album) else ""
            artist = parts[1] if len(parts) > 1 else ""
            title_font = QFont(option.font)
            title_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.setPen(_TEXT)
            title_metrics = QFontMetrics(title_font)
            text_rect = option.rect.adjusted(12, cover_size + 23, -12, -6)
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                title_metrics.elidedText(
                    title, Qt.TextElideMode.ElideRight, text_rect.width()
                ),
            )
            artist_font = QFont(option.font)
            artist_font.setPointSize(max(8, artist_font.pointSize() - 1))
            painter.setFont(artist_font)
            painter.setPen(_MUTED)
            artist_rect = text_rect.adjusted(0, title_metrics.height() + 3, 0, 0)
            painter.drawText(
                artist_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                QFontMetrics(artist_font).elidedText(
                    artist, Qt.TextElideMode.ElideRight, artist_rect.width()
                ),
            )
            if focused:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#4b83b7"), 2.0))
                painter.drawRoundedRect(card.adjusted(2, 2, -2, -2), 7, 7)
            elif hovered and not selected:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#b7c8d8"), 1.0))
                painter.drawRoundedRect(card.adjusted(1, 1, -1, -1), 7, 7)
        finally:
            painter.restore()

    @staticmethod
    def _draw_placeholder(painter: QPainter, rect) -> None:
        center = rect.center()
        diameter = max(24, int(min(rect.width(), rect.height()) * 0.62))
        record = rect.adjusted(
            (rect.width() - diameter) // 2,
            (rect.height() - diameter) // 2,
            -(rect.width() - diameter) // 2,
            -(rect.height() - diameter) // 2,
        )
        painter.setBrush(QColor("#31465c"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(record)
        painter.setPen(QPen(QColor("#72849a"), 1.0))
        for inset in (7, 15, 23):
            ring = record.adjusted(inset, inset, -inset, -inset)
            if ring.width() > 0:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(ring)
        label = max(8, diameter // 4)
        painter.setBrush(_ACCENT)
        painter.setPen(QPen(QColor("#ffffff"), 1.0))
        painter.drawEllipse(
            center.x() - label // 2,
            center.y() - label // 2,
            label,
            label,
        )

    def sizeHint(self, option: QStyleOptionViewItem, _index) -> QSize:
        return QSize(option.rect.width(), 256)


class InitialsGridDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
            hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
            card = option.rect.adjusted(6, 5, -6, -5)
            fill = QLinearGradient(card.topLeft(), card.bottomLeft())
            fill.setColorAt(0, QColor("#ffffff"))
            fill.setColorAt(1, QColor("#f4f7fa"))
            if selected:
                fill.setColorAt(0, QColor("#edf5fc"))
                fill.setColorAt(1, QColor("#e0ebf6"))
            painter.setBrush(fill)
            painter.setPen(
                QPen(QColor("#9eb7cf" if selected else "#dbe2e9"), 1.0)
            )
            painter.drawRoundedRect(card, 8, 8)
            artist = index.data(Qt.ItemDataRole.UserRole)
            name = artist.name if isinstance(artist, Artist) else ""
            initials = "".join(
                word[0] for word in name.split()[:2] if word
            ).upper()
            avatar_size = min(92, max(0, card.width() - 48))
            avatar_rect = option.rect.adjusted(0, 17, 0, 0)
            avatar_rect.setLeft(option.rect.center().x() - avatar_size // 2)
            avatar_rect.setWidth(avatar_size)
            avatar_rect.setHeight(avatar_size)
            painter.setPen(QPen(QColor("#cbd6e0"), 1.0))
            painter.setBrush(QColor("#e8eff5"))
            painter.drawEllipse(avatar_rect)
            avatar_font = QFont(option.font)
            avatar_font.setPointSize(max(16, avatar_size // 3))
            avatar_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(avatar_font)
            painter.setPen(QColor("#536d86"))
            painter.drawText(
                avatar_rect,
                Qt.AlignmentFlag.AlignCenter,
                initials,
            )
            name_font = QFont(option.font)
            name_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(name_font)
            painter.setPen(_TEXT)
            text_rect = option.rect.adjusted(10, avatar_size + 25, -10, -5)
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                QFontMetrics(name_font).elidedText(
                    name, Qt.TextElideMode.ElideRight, text_rect.width()
                ),
            )
            if focused:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#4b83b7"), 2.0))
                painter.drawRoundedRect(card.adjusted(2, 2, -2, -2), 7, 7)
            elif hovered and not selected:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#b7c8d8"), 1.0))
                painter.drawRoundedRect(card.adjusted(1, 1, -1, -1), 7, 7)
        finally:
            painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, _index) -> QSize:
        return QSize(option.rect.width(), 164)


class PlaylistGridDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            focused = bool(option.state & QStyle.StateFlag.State_HasFocus)
            card = option.rect.adjusted(6, 5, -6, -5)
            painter.setBrush(QColor("#e9eff5" if selected else "#ffffff"))
            painter.setPen(QPen(QColor("#9eb7cf" if selected else "#dbe2e9"), 1.0))
            painter.drawRoundedRect(card, 8, 8)
            playlist = index.data(Qt.ItemDataRole.UserRole)
            title = playlist.name if isinstance(playlist, Playlist) else ""
            count = len(playlist.track_ids) if isinstance(playlist, Playlist) else 0
            icon_rect = option.rect.adjusted(0, 16, 0, 0)
            icon_rect.setLeft(option.rect.center().x() - 40)
            icon_rect.setWidth(80)
            icon_rect.setHeight(80)
            painter.setBrush(QColor("#f8edf0"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(icon_rect, 15, 15)
            painter.setPen(QPen(_ACCENT, 2.0))
            for line in range(3):
                y = icon_rect.top() + 28 + line * 14
                painter.drawLine(
                    icon_rect.left() + 21,
                    y,
                    icon_rect.right() - 18 - line * 5,
                    y,
                )
            title_font = QFont(option.font)
            title_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.setPen(_TEXT)
            title_rect = option.rect.adjusted(12, 108, -12, -32)
            painter.drawText(
                title_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                QFontMetrics(title_font).elidedText(
                    title, Qt.TextElideMode.ElideRight, title_rect.width()
                ),
            )
            painter.setFont(option.font)
            painter.setPen(_MUTED)
            painter.drawText(
                option.rect.adjusted(8, 132, -8, -8),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                f"{count} canciones",
            )
            if focused:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#4b83b7"), 2.0))
                painter.drawRoundedRect(card.adjusted(2, 2, -2, -2), 7, 7)
        finally:
            painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, _index) -> QSize:
        return QSize(option.rect.width(), 176)


class _ResponsiveGridList(QListWidget):
    def __init__(
        self, *, cell_height: int, delegate: QStyledItemDelegate, parent=None
    ) -> None:
        super().__init__(parent)
        self._cell_height = cell_height
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(2)
        self.setItemDelegate(delegate)
        self._update_grid()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_grid()

    def _update_grid(self) -> None:
        width = max(1, self.viewport().width())
        columns = max(1, width // 208)
        cell_width = max(176, width // columns)
        self.setGridSize(QSize(cell_width, self._cell_height))


class AlbumGridView(_ResponsiveGridList):
    def __init__(self, parent=None) -> None:
        super().__init__(
            cell_height=256,
            delegate=AlbumGridDelegate(),
            parent=parent,
        )
        self.setObjectName("albumGrid")
        self.setAccessibleName("Álbumes")


class ArtistGridView(_ResponsiveGridList):
    def __init__(self, parent=None) -> None:
        super().__init__(
            cell_height=164,
            delegate=InitialsGridDelegate(),
            parent=parent,
        )
        self.setObjectName("artistGrid")
        self.setAccessibleName("Artistas")


class PlaylistGridView(_ResponsiveGridList):
    def __init__(self, parent=None) -> None:
        super().__init__(
            cell_height=176,
            delegate=PlaylistGridDelegate(),
            parent=parent,
        )
        self.setObjectName("playlistGrid")
        self.setAccessibleName("Playlists")


class TrackTableModel(QAbstractTableModel):
    _columns = ("Título", "Artista", "Álbum", "Duración", "Formato")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tracks: tuple[Track, ...] = ()
        self._artists: dict[str, str] = {}
        self._albums: dict[str, str] = {}

    @property
    def tracks(self) -> tuple[Track, ...]:
        return self._tracks

    def set_tracks(
        self, tracks: tuple[Track, ...], snapshot: LibrarySnapshot
    ) -> None:
        self.beginResetModel()
        self._tracks = tracks
        self._artists = {artist.id: artist.name for artist in snapshot.artists}
        self._albums = {album.id: album.title for album in snapshot.albums}
        self.endResetModel()

    def track_at(self, row: int) -> Track | None:
        if 0 <= row < len(self._tracks):
            return self._tracks[row]
        return None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._tracks)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._columns)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        track = self.track_at(index.row())
        if track is None:
            return None
        if role == Qt.ItemDataRole.UserRole:
            return track
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() == 3:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        values = (
            track.title,
            ", ".join(self._artists.get(item, "") for item in track.artist_ids),
            self._albums.get(track.album_id or "", ""),
            self._format_duration(track.duration_seconds),
            (track.format or "").upper(),
        )
        return values[index.column()]

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self._columns)
        ):
            return self._columns[section]
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if not 0 <= column < len(self._columns):
            return
        keys = (
            lambda track: track.title.casefold(),
            lambda track: ", ".join(
                self._artists.get(item, "") for item in track.artist_ids
            ).casefold(),
            lambda track: self._albums.get(track.album_id or "", "").casefold(),
            lambda track: track.duration_seconds
            if track.duration_seconds is not None
            else -1.0,
            lambda track: (track.format or "").casefold(),
        )
        persistent_indexes = self.persistentIndexList()
        self.layoutAboutToBeChanged.emit()
        previous_tracks = self._tracks
        self._tracks = tuple(
            sorted(
                self._tracks,
                key=keys[column],
                reverse=order == Qt.SortOrder.DescendingOrder,
            )
        )
        row_by_track_id = {
            track.id: row for row, track in enumerate(self._tracks)
        }
        updated_indexes = [
            self.index(
                row_by_track_id[previous_tracks[index.row()].id],
                index.column(),
            )
            for index in persistent_indexes
        ]
        self.changePersistentIndexList(persistent_indexes, updated_indexes)
        self.layoutChanged.emit()

    @staticmethod
    def _format_duration(seconds: float | None) -> str:
        if seconds is None:
            return ""
        total_seconds = max(0, int(seconds))
        minutes, remainder = divmod(total_seconds, 60)
        return f"{minutes}:{remainder:02d}"


class TrackTableView(QTableView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAccessibleName("Canciones")
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.setSortingEnabled(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(42)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(72)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_column_menu)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def _show_column_menu(self, position) -> None:
        model = self.model()
        if model is None:
            return
        menu = QMenu(self)
        for column in range(model.columnCount()):
            label = model.headerData(
                column,
                Qt.Orientation.Horizontal,
                Qt.ItemDataRole.DisplayRole,
            )
            action = menu.addAction(str(label))
            action.setCheckable(True)
            action.setChecked(not self.isColumnHidden(column))
            action.toggled.connect(
                lambda visible, target=column: self.setColumnHidden(
                    target, not visible
                )
            )
        menu.exec(self.horizontalHeader().mapToGlobal(position))
