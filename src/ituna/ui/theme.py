from __future__ import annotations

from PySide6.QtWidgets import QWidget


def apply_ituna_theme(widget: QWidget) -> None:
    widget.setStyleSheet(
        """
        QWidget {
            color: #29394b;
            font-size: 10pt;
        }
        QMainWindow {
            background: #e7edf3;
        }
        #topToolbar {
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #fbfcfe, stop:1 #e8edf3);
            border-bottom: 1px solid #c5ced8;
        }
        #topToolbar QLabel {
            background: transparent;
        }
        #playbackBar {
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #f6f8fa, stop:1 #dce4ec);
            border-bottom: 1px solid #bdc8d3;
        }
        #playbackBar QLabel {
            background: transparent;
        }
        #playbackArtist, #playbackTime {
            color: #64778a;
            font-size: 9pt;
        }
        #sidebar {
            background: #e8edf3;
            border-right: 1px solid #c5ced8;
        }
        #sidebarScroll, #sidebarScroll > QWidget > QWidget {
            background: transparent;
            border: 0;
        }
        #sidebarBrand {
            color: #27394b;
            font-size: 21pt;
            font-weight: 700;
        }
        #sidebarSubtitle, #detailEyebrow {
            color: #6a7b8d;
            font-size: 8pt;
            font-weight: 700;
            letter-spacing: 1px;
        }
        #sidebarNavigation {
            min-height: 36px;
            text-align: left;
            padding: 6px 10px;
            color: #3c4e60;
            background: transparent;
            border: 1px solid transparent;
            border-radius: 6px;
        }
        #sidebarNavigation:hover {
            color: #24384c;
            background: #dce5ee;
        }
        #sidebarNavigation:checked {
            color: #8f1b30;
            background: #f5e5e8;
            border-color: #e2c5cb;
            font-weight: 650;
        }
        #sidebarNavigation:focus {
            border-color: #6388ad;
        }
        #sidebarSection {
            color: #657587;
            background: transparent;
            border: 0;
            padding: 5px 3px;
            font-size: 8pt;
            font-weight: 700;
            text-align: left;
        }
        #sidebarSection:hover {
            color: #33475b;
        }
        #sidebarEmptySources {
            color: #758596;
            padding: 3px 4px;
        }
        QListWidget {
            color: #29394b;
            background: #ffffff;
            border: 1px solid #d5dde5;
            outline: 0;
        }
        QListWidget#sidebarSources {
            background: transparent;
            border: 0;
        }
        QListWidget::item {
            padding: 6px;
        }
        QListWidget::item:selected {
            color: #8f1b30;
            background: #f5e5e8;
        }
        #libraryContent, #queuePanel, #collectionDetail {
            background: #f4f7fa;
        }
        #albumGrid, #artistGrid, #playlistGrid {
            background: transparent;
            border: 0;
            outline: 0;
            padding: 4px;
        }
        QTableView {
            background: #ffffff;
            alternate-background-color: #f5f8fb;
            border: 1px solid #d5dde5;
            gridline-color: transparent;
            selection-background-color: #e0ebf6;
            selection-color: #26394d;
            outline: 0;
        }
        QTableView::item {
            border-bottom: 1px solid #edf0f3;
            padding: 4px 8px;
        }
        QTableView::item:hover {
            background: #f1f6fa;
        }
        QTableView::item:selected {
            background: #e3edf7;
            color: #26394d;
        }
        QHeaderView::section {
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #f9fafc, stop:1 #e9eef3);
            color: #4a5b6d;
            border: 0;
            border-right: 1px solid #d8dfe6;
            border-bottom: 1px solid #ccd5de;
            padding: 8px 10px;
            font-size: 9pt;
            font-weight: 650;
        }
        QPushButton, QToolButton {
            color: #34485c;
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #ffffff, stop:1 #e8edf3);
            border: 1px solid #bec9d4;
            border-radius: 5px;
            padding: 6px 10px;
        }
        QPushButton:hover, QToolButton:hover {
            color: #25384b;
            border-color: #8ea3b8;
            background: #f8fbfd;
        }
        QPushButton:pressed, QToolButton:pressed,
        QPushButton:checked, QToolButton:checked {
            background: #dce7f1;
            border-color: #94a8bb;
        }
        QPushButton:disabled, QToolButton:disabled {
            color: #98a4af;
            background: #eef1f4;
            border-color: #d9dfe5;
        }
        QPushButton:focus, QToolButton:focus, QLineEdit:focus,
        QComboBox:focus, QListWidget:focus, QTableView:focus {
            border: 1px solid #4b83b7;
        }
        QPushButton#primaryAction {
            color: #ffffff;
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #d33b4e, stop:1 #a81d32);
            border-color: #95172b;
            padding: 8px 16px;
            font-weight: 650;
        }
        QPushButton#primaryAction:hover {
            background: #d74456;
        }
        QPushButton#primaryAction:disabled {
            color: #f4e9eb;
            background: #c999a1;
            border-color: #bd8b94;
        }
        QPushButton#queueToggle {
            min-width: 46px;
        }
        QPushButton#detailBackButton {
            color: #526579;
            background: transparent;
            border: 0;
            text-align: left;
            padding: 5px 4px;
        }
        QPushButton#detailBackButton:hover {
            color: #a51d31;
            background: #e9eef3;
        }
        QLineEdit, QComboBox {
            color: #29394b;
            background: #ffffff;
            border: 1px solid #c6d0da;
            border-radius: 5px;
            padding: 6px 8px;
            selection-background-color: #b6ccdf;
        }
        QComboBox::drop-down {
            width: 22px;
            border: 0;
        }
        #detailHero {
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #eef3f8, stop:1 #dfe7ef);
            border: 1px solid #d1dbe5;
            border-radius: 10px;
        }
        #detailTitle {
            color: #27394c;
            font-size: 25pt;
            font-weight: 700;
        }
        #detailSubtitle {
            color: #607387;
            font-size: 11pt;
        }
        #detailSectionTitle {
            color: #3c5064;
            font-size: 13pt;
            font-weight: 650;
        }
        #albumDetailCover {
            color: #708194;
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #dce5ed, stop:1 #c8d4df);
            border: 1px solid #b5c3d0;
            border-radius: 5px;
        }
        #emptyState {
            color: #748597;
            background: #f8fafc;
            border: 1px dashed #cbd5df;
            border-radius: 8px;
            padding: 20px;
        }
        #homeHero {
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #ffffff, stop:1 #e8eff6);
            border: 1px solid #d3dde6;
            border-radius: 12px;
        }
        #homeEyebrow {
            color: #667b8f;
            font-size: 9pt;
            font-weight: 700;
            letter-spacing: 1px;
        }
        #homeHeadline {
            color: #293a4c;
            font-size: 31pt;
            font-weight: 700;
        }
        #homeDescription {
            color: #617488;
            font-size: 12pt;
        }
        #queuePanel {
            border-left: 1px solid #d3dce5;
        }
        QSplitter::handle {
            background: #d7dfe7;
        }
        QSplitter::handle:horizontal {
            width: 1px;
        }
        QSlider::groove:horizontal {
            height: 4px;
            background: #c2ccd6;
            border-radius: 2px;
        }
        QSlider::sub-page:horizontal {
            background: #9c2a3d;
            border-radius: 2px;
        }
        QSlider::handle:horizontal {
            width: 12px;
            margin: -5px 0;
            border: 1px solid #8e9eae;
            border-radius: 6px;
            background: #ffffff;
        }
        QProgressBar#downloadProgress {
            background: #e0e6ec;
            border: 1px solid #c8d1db;
            border-radius: 4px;
            text-align: center;
        }
        QProgressBar#downloadProgress::chunk {
            background: #b92239;
            border-radius: 3px;
        }
        QScrollBar:vertical {
            width: 10px;
            background: transparent;
            margin: 2px;
        }
        QScrollBar::handle:vertical {
            min-height: 28px;
            background: #c3ced8;
            border-radius: 4px;
        }
        QScrollBar::handle:vertical:hover {
            background: #a9b8c6;
        }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
            background: transparent;
            height: 0;
        }
        """
    )
