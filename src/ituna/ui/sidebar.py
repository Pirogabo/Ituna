from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class LibrarySidebar(QFrame):
    page_requested = Signal(int)
    add_folder_requested = Signal()
    remove_source_requested = Signal()
    connect_jellyfin_requested = Signal()

    _pages = (
        ("Inicio", "home"),
        ("Artistas", "artist"),
        ("Álbumes", "album"),
        ("Canciones", "songs"),
        ("Playlists", "playlist"),
        ("Favoritos", "favorite"),
        ("Descargas", "download"),
        ("Dispositivos", "device"),
        ("Sync Review", "sync"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self._collapsed = False
        self._current_page = 0
        self._navigation: list[QPushButton] = []
        self._brand_text: QLabel
        self._subtitle: QLabel

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setObjectName("sidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("sidebarContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 14, 10, 14)
        layout.setSpacing(6)

        brand_row = QHBoxLayout()
        self.brand_icon = QLabel()
        self.brand_icon.setObjectName("sidebarBrandIcon")
        brand_row.addWidget(self.brand_icon)
        self._brand_text = QLabel("Ituna")
        self._brand_text.setObjectName("sidebarBrand")
        brand_row.addWidget(self._brand_text)
        brand_row.addStretch(1)
        layout.addLayout(brand_row)
        self._subtitle = QLabel("TU MÚSICA, EN TODAS PARTES")
        self._subtitle.setObjectName("sidebarSubtitle")
        layout.addWidget(self._subtitle)
        layout.addSpacing(8)

        self.library_toggle, self.library_section = self._collapsible_section(
            "BIBLIOTECA", expanded=True
        )
        layout.addWidget(self.library_toggle)
        library_layout = QVBoxLayout(self.library_section)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(3)
        for index, (name, icon_name) in enumerate(self._pages):
            button = QPushButton(name)
            button.setObjectName("sidebarNavigation")
            button.setFlat(True)
            button.setCheckable(True)
            button.setIcon(self._navigation_icon(icon_name, selected=False))
            button.setIconSize(self._icon_size())
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda checked=False, page=index: self.page_requested.emit(page)
            )
            library_layout.addWidget(button)
            self._navigation.append(button)

        layout.addWidget(self.library_section)
        self.sources_toggle, self.sources_section = self._collapsible_section(
            "FUENTES", expanded=True
        )
        layout.addWidget(self.sources_toggle)
        sources_layout = QVBoxLayout(self.sources_section)
        sources_layout.setContentsMargins(0, 0, 0, 0)
        sources_layout.setSpacing(5)
        self.source_empty_label = QLabel("Aún no hay fuentes")
        self.source_empty_label.setObjectName("sidebarEmptySources")
        self.source_empty_label.setWordWrap(True)
        sources_layout.addWidget(self.source_empty_label)
        self.source_list = QListWidget()
        self.source_list.setObjectName("sidebarSources")
        self.source_list.setMaximumHeight(148)
        self.source_list.setFrameShape(QFrame.Shape.NoFrame)
        self.source_list.setVisible(False)
        sources_layout.addWidget(self.source_list)

        self.add_folder_button = QPushButton("Añadir carpeta local")
        self.add_folder_button.clicked.connect(self.add_folder_requested)
        sources_layout.addWidget(self.add_folder_button)
        self.remove_source_button = QPushButton("Quitar fuente")
        self.remove_source_button.clicked.connect(self.remove_source_requested)
        sources_layout.addWidget(self.remove_source_button)
        self.connect_jellyfin_button = QPushButton("Conectar Jellyfin")
        self.connect_jellyfin_button.clicked.connect(
            self.connect_jellyfin_requested
        )
        sources_layout.addWidget(self.connect_jellyfin_button)
        layout.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)
        self._content = content
        self._scroll = scroll
        self.set_current_page(0)

    @staticmethod
    def _icon_size() -> QSize:
        return QSize(19, 19)

    def _collapsible_section(
        self, title: str, *, expanded: bool
    ) -> tuple[QToolButton, QWidget]:
        toggle = QToolButton()
        toggle.setObjectName("sidebarSection")
        toggle.setText(title)
        toggle.setCheckable(True)
        toggle.setChecked(expanded)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        section = QWidget()
        section.setVisible(expanded)

        def set_expanded(is_expanded: bool) -> None:
            toggle.setArrowType(
                Qt.ArrowType.DownArrow if is_expanded else Qt.ArrowType.RightArrow
            )
            section.setVisible(is_expanded)

        toggle.toggled.connect(set_expanded)
        set_expanded(expanded)
        return toggle, section

    @property
    def navigation_buttons(self) -> tuple[QPushButton, ...]:
        return tuple(self._navigation)

    @property
    def page_names(self) -> tuple[str, ...]:
        return tuple(name for name, _icon in self._pages)

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_current_page(self, index: int) -> None:
        self._current_page = index
        for page_index, (button, (_name, icon_name)) in enumerate(
            zip(self._navigation, self._pages)
        ):
            button.setChecked(page_index == index)
            button.setIcon(
                self._navigation_icon(icon_name, selected=page_index == index)
            )

    def set_sources_visible(self, visible: bool) -> None:
        self.source_list.setVisible(visible and self.source_list.count() > 0)
        self.source_empty_label.setVisible(visible and self.source_list.count() == 0)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        if collapsed:
            self.setMinimumWidth(64)
            self.setMaximumWidth(72)
            self._content.layout().setContentsMargins(7, 12, 7, 12)
            self._brand_text.hide()
            self._subtitle.hide()
            self.library_toggle.hide()
            self.sources_toggle.hide()
            self.sources_section.hide()
            for button, (name, _icon) in zip(self._navigation, self._pages):
                button.setText("")
                button.setToolTip(name)
                button.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
                )
                button.setMinimumHeight(42)
                button.setStyleSheet("text-align: center; padding: 8px;")
        else:
            self.setMinimumWidth(208)
            self.setMaximumWidth(278)
            self._content.layout().setContentsMargins(12, 14, 10, 14)
            self._brand_text.show()
            self._subtitle.show()
            self.library_toggle.show()
            self.sources_toggle.show()
            self.sources_section.setVisible(self.sources_toggle.isChecked())
            for button, (name, _icon) in zip(self._navigation, self._pages):
                button.setText(name)
                button.setToolTip(name)
                button.setMinimumHeight(38)
                button.setStyleSheet("")
        self.set_current_page(self._current_page)

    @staticmethod
    def _navigation_icon(name: str, *, selected: bool) -> QIcon:
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor("#a22035" if selected else "#657a8e")
        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if name == "home":
            painter.drawPolyline(
                QPolygonF(
                    (
                        QPointF(3, 11),
                        QPointF(12, 3.5),
                        QPointF(21, 11),
                    )
                )
            )
            painter.drawRoundedRect(QRectF(5.5, 10, 13, 10), 1.4, 1.4)
            painter.drawLine(10, 20, 10, 14)
            painter.drawLine(14, 14, 14, 20)
        elif name == "artist":
            painter.drawEllipse(QRectF(8.5, 3.5, 7, 7))
            painter.drawArc(QRectF(5, 12, 14, 10), 0, 180 * 16)
            painter.drawArc(QRectF(1, 7, 8, 8), 35 * 16, 180 * 16)
            painter.drawArc(QRectF(15, 7, 8, 8), -35 * 16, 180 * 16)
        elif name == "album":
            painter.drawRoundedRect(QRectF(3, 3, 18, 18), 2, 2)
            painter.drawEllipse(QRectF(7, 7, 10, 10))
            painter.drawEllipse(QRectF(10.5, 10.5, 3, 3))
        elif name in {"songs", "playlist"}:
            for y in (6, 12, 18):
                painter.drawLine(8, y, 21, y)
            if name == "songs":
                for y in (6, 12, 18):
                    painter.drawEllipse(QRectF(3.2, y - 1.2, 2.4, 2.4))
            else:
                painter.drawLine(4, 6, 4, 18)
                painter.drawLine(4, 6, 6, 6)
                painter.drawLine(4, 12, 6, 12)
                painter.drawLine(4, 18, 6, 18)
        elif name == "favorite":
            heart = QPainterPath()
            heart.moveTo(12, 20)
            heart.cubicTo(10, 18, 3, 13, 3, 8)
            heart.cubicTo(3, 3, 9, 2, 12, 7)
            heart.cubicTo(15, 2, 21, 3, 21, 8)
            heart.cubicTo(21, 13, 14, 18, 12, 20)
            painter.drawPath(heart)
        elif name == "download":
            painter.drawLine(12, 3, 12, 15)
            painter.drawPolyline(
                QPolygonF((QPointF(7, 11), QPointF(12, 16), QPointF(17, 11)))
            )
            painter.drawLine(4, 19, 20, 19)
            painter.drawLine(5, 19, 5, 21)
            painter.drawLine(19, 19, 19, 21)
        elif name == "device":
            painter.drawRoundedRect(QRectF(6, 2.5, 12, 19), 2.2, 2.2)
            painter.drawLine(10, 5, 14, 5)
            painter.drawEllipse(QRectF(11, 18, 2, 2))
        elif name == "sync":
            painter.drawArc(QRectF(4, 4, 16, 16), 35 * 16, 145 * 16)
            painter.drawPolyline(
                QPolygonF((QPointF(17, 5), QPointF(20, 5), QPointF(20, 8)))
            )
            painter.drawArc(QRectF(4, 4, 16, 16), 215 * 16, 145 * 16)
            painter.drawPolyline(
                QPolygonF((QPointF(7, 19), QPointF(4, 19), QPointF(4, 16)))
            )
        painter.end()
        return QIcon(pixmap)
