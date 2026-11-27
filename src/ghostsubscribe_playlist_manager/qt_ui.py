from __future__ import annotations

lazy import logging
lazy import os
lazy import threading
lazy from collections.abc import Callable
lazy from pathlib import Path
lazy from typing import Any, override

lazy import wget
lazy from packaging.version import Version
lazy from PySide6.QtCore import QEasingCurve, QEvent, QObject, Qt, QThread, QTimer, QVariantAnimation, Signal
lazy from PySide6.QtGui import QAction, QColor, QCursor, QMouseEvent, QPainter, QPaintEvent, QPalette
lazy from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .__version__ import __version__
lazy from . import auto_adder, youtube
lazy from .config import AUTO_ADDER_PATH, config
lazy from .get_latest_release import Release, get_latest_release

LOGGER = logging.getLogger(__name__)
VIDEO_FILTERS = (
    ("All videos", "all_videos"),
    ("Full videos only", "full_videos_only"),
    ("Livestreams only", "livestreams_only"),
    ("Shorts only", "shorts_only"),
)
AUTO_ADDER_ACTION_BUTTON_STYLE = (
    "QPushButton { border: 1px solid palette(mid); border-radius: 4px; "
    "background-color: palette(alternate-base); color: palette(button-text); }"
    "QPushButton:hover { background-color: palette(light); }"
    "QPushButton:pressed { background-color: palette(mid); }"
    "QPushButton:disabled { background-color: palette(alternate-base); color: palette(midlight); }"
    "QPushButton:focus { border-color: palette(highlight); }"
)


def show_error(parent: QWidget, title: str, message: str) -> None:
    QMessageBox.critical(parent, title, message)


def handle_error(parent: QWidget, title: str) -> None:
    LOGGER.exception("%s", title)
    show_error(parent, title, "The operation failed. See the application log for details.")


class ReleaseCheckWorker(QThread):
    finished_check = Signal(object)

    def run(self) -> None:
        self.finished_check.emit(get_latest_release())


class LogBridge(QObject):
    message = Signal(str)


class WindowLogHandler(logging.Handler):
    def __init__(self, bridge: LogBridge, level: int = logging.ERROR) -> None:
        super().__init__(level)
        self.bridge = bridge

    def emit(self, record: logging.LogRecord) -> None:
        self.bridge.message.emit(self.format(record))


class LoggedDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.log_display = QPlainTextEdit(self)
        self.log_display.setReadOnly(True)
        self.log_display.setMaximumBlockCount(1000)
        self.log_display.hide()
        self.log_bridge = LogBridge(self)
        self.log_bridge.message.connect(self._show_log)
        self.log_handler = WindowLogHandler(self.log_bridge)
        logging.getLogger().addHandler(self.log_handler)
        self.finished.connect(self._detach_log_handler)

    def _show_log(self, message: str) -> None:
        if not self.log_display.isVisible():
            layout = self.layout()
            if layout is None:
                raise RuntimeError("The dialog layout has not been initialized.")
            layout.addWidget(self.log_display)
            self.log_display.show()
        self.log_display.appendPlainText(message)

    def _detach_log_handler(self, _: int = 0) -> None:
        logging.getLogger().removeHandler(self.log_handler)

    @override
    def closeEvent(self, event: Any) -> None:
        self._detach_log_handler()
        super().closeEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, run_directly: bool = False) -> None:
        super().__init__()
        self.setMinimumSize(640, 420)

        utils_menu = self.menuBar().addMenu("Utils")
        utilities: tuple[tuple[str, Callable[[], None]], ...] = (
            ("Add to Playlist", self.add_to_playlist),
            ("Download Channel Icon", self.download_channel_icon),
            ("Remove Playlist entries up to index", self.remove_playlist_entries),
        )
        for label, callback in utilities:
            action = QAction(label, self)
            action.triggered.connect(callback)
            utils_menu.addAction(action)

        help_menu = self.menuBar().addMenu("Help")
        help_menu_about = help_menu.addAction("About")
        help_menu_about.triggered.connect(self._about)
        help_menu_bugreport = help_menu.addAction("Report a bug")
        help_menu_bugreport.triggered.connect(self._bug)
        help_menu_updates = help_menu.addAction("Check for updates")
        help_menu_updates.triggered.connect(self._updatecheck)

        self.auto_adders = AutoAdderPanel(self, run_directly=run_directly)
        self.setCentralWidget(self.auto_adders)

    def _about(self) -> None:
        msg = QMessageBox(self)
        msg.setWindowTitle("About")
        msg.setTextFormat(Qt.TextFormat.RichText)
        msg.setText(
            f"GhostSubscribe Playlist Manager - v{__version__}<br><br>"
            "A tool for effortlessly managing ghost subscriptions and playlists on YouTube.<br><br>"
            '<a href="https://github.com/TheTimebreaker/ghostsubscribe-playlist-manager">'
            "GitHub project page</a>"
        )
        msg.setIcon(QMessageBox.Icon.Information)
        msg.exec()

    def _bug(self) -> None:
        msg = QMessageBox(self)
        msg.setWindowTitle("Submit a bug report")
        msg.setTextFormat(Qt.TextFormat.RichText)
        msg.setText(
            f"GhostSubscribe Playlist Manager - v{__version__}<br><br>"
            "If you have encountered a bug, unexpected behavior have a feature request that you want to let us know about, "
            "feel free to create a report under the link below.<br><br>"
            '<a href="https://github.com/TheTimebreaker/ghostsubscribe-playlist-manager/issues">'
            "Create a bug report or suggest a new feature</a>"
        )
        msg.setIcon(QMessageBox.Icon.Information)
        msg.exec()

    def _updatecheck(self) -> None:
        self.msg = QMessageBox(self)
        self.msg.setWindowTitle("Update checker")
        self.msg.setText("Please wait while checking for updates...")
        self.msg.setIcon(QMessageBox.Icon.Information)
        self.msg.setStandardButtons(QMessageBox.StandardButton.NoButton)
        self.msg.show()

        self.worker = ReleaseCheckWorker(self)
        self.worker.finished_check.connect(self._on_release_checked)
        self.worker.start()

    def _on_release_checked(self, release: Release) -> None:
        if release is None:
            text = (
                "Something went wrong while trying to check for the latest release.\n"
                "Check your internet connection and whether GitHub is online "
                "and then try again (maybe later)."
            )
            icon = QMessageBox.Icon.Warning
        elif Version(release.version) == __version__:
            text = "You are already up-to-date. No newer version has been released."
            icon = QMessageBox.Icon.Information
        elif Version(release.version) > __version__:
            text = f"There is a newer version released.<br>" f'<a href="{release.url}">Go to the release page.</a>'  # noqa: ISC001
            icon = QMessageBox.Icon.Information
        else:
            self.msg.close()
            self.worker.deleteLater()
            return

        self.msg.setWindowTitle("Update checker")
        self.msg.setText(text)
        self.msg.setIcon(icon)
        self.msg.setStandardButtons(QMessageBox.StandardButton.Ok)

        self.worker.deleteLater()

    def add_to_playlist(self) -> None:
        AddToPlaylistDialog(self).exec()

    def download_channel_icon(self) -> None:
        DownloadChannelIconDialog(self).exec()

    def remove_playlist_entries(self) -> None:
        RemovePlaylistEntriesDialog(self).exec()

    @override
    def closeEvent(self, event: Any) -> None:
        worker = self.auto_adders.worker
        if worker and worker.isRunning():
            self.auto_adders.close_when_done = True
            self.auto_adders.stop_event.set()
            self.auto_adders.run_all_button.setText("Cancelling...")
            self.auto_adders.run_all_button.setEnabled(False)
            event.ignore()
            return
        self.auto_adders.shutdown()
        super().closeEvent(event)


class AddToPlaylistDialog(LoggedDialog):
    SOURCES = ("Video", "Playlist", "Channel Uploads")

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add to playlist")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Please select your options for adding something to a playlist.", self))

        self.source_group = QButtonGroup(self)
        source_layout = QFormLayout()
        self.source_entries: dict[str, QLineEdit] = {}
        self.source_radios: dict[str, QRadioButton] = {}
        for index, source in enumerate(self.SOURCES):
            radio = QRadioButton(source, self)
            entry = QLineEdit(self)
            radio.toggled.connect(lambda checked, entry=entry: entry.setEnabled(checked))
            self.source_group.addButton(radio, index)
            source_layout.addRow(radio, entry)
            self.source_entries[source] = entry
            self.source_radios[source] = radio
        self.source_radios["Video"].setChecked(True)
        layout.addLayout(source_layout)

        self.filter_combo = QComboBox(self)
        for label, _ in VIDEO_FILTERS:
            self.filter_combo.addItem(label)
        self.filter_combo.hide()
        layout.addWidget(self.filter_combo)
        self.source_radios["Channel Uploads"].toggled.connect(self.filter_combo.setVisible)

        form = QFormLayout()
        self.target_entry = QLineEdit(self)
        form.addRow("Target playlist ID:", self.target_entry)
        layout.addLayout(form)
        self._add_buttons(layout, self.confirm, self.reject)

    def confirm(self) -> None:
        source = self.SOURCES[self.source_group.checkedId()]
        source_id = self.source_entries[source].text().strip()
        target_id = self.target_entry.text().strip()
        if not source_id:
            show_error(self, "Missing source", f"No source {source} ID given.")
            return
        if not target_id:
            show_error(self, "Missing target", "No target playlist ID given.")
            return

        try:
            target = youtube.Playlist(target_id)
            if not target.verify():
                show_error(self, "Invalid playlist", "The entered target playlist ID is invalid.")
                return

            if source == "Video":
                video = youtube.Video(source_id)
                if not video.verify():
                    show_error(self, "Invalid video", "The entered source video ID is invalid.")
                    return
                success = youtube.add_video_to_playlist(video.id, target_playlist=target)
            elif source == "Playlist":
                playlist = youtube.Playlist(source_id)
                if not playlist.verify():
                    show_error(self, "Invalid playlist", "The entered source playlist ID is invalid.")
                    return
                success = youtube.add_playlist_to_playlist(src_playlist=playlist, target_playlist=target)
            else:
                channel = youtube.Channel(source_id)
                if not channel.verify():
                    show_error(self, "Invalid channel", "The entered source channel ID is invalid.")
                    return
                filter_value = VIDEO_FILTERS[self.filter_combo.currentIndex()][1]
                success = youtube.add_channeluploads_to_playlist(
                    src_channel=channel,
                    target_playlist=target,
                    full_videos_only=filter_value == "full_videos_only",
                    livestreams_only=filter_value == "livestreams_only",
                    shorts_only=filter_value == "shorts_only",
                )
        except Exception:
            handle_error(self, "Could not add content to the playlist")
            return

        if success:
            QMessageBox.information(self, "Success", "All videos have been successfully added to your target playlist.")
            self.accept()
        else:
            show_error(self, "Adding failed", "Some videos could not be added to your target playlist.")

    def _add_buttons(self, layout: QVBoxLayout, confirm: Callable[[], None], cancel: Callable[[], None]) -> None:
        buttons = QHBoxLayout()
        ok_button = QPushButton("Confirm", self)
        ok_button.clicked.connect(confirm)
        cancel_button = QPushButton("Cancel", self)
        cancel_button.clicked.connect(cancel)
        buttons.addWidget(ok_button)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)


class RemovePlaylistEntriesDialog(LoggedDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Remove Playlist entries up to index")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.playlist_entry = QLineEdit(self)
        form.addRow("Playlist ID:", self.playlist_entry)
        self.index = QSpinBox(self)
        self.index.setRange(1, 5000)
        self.index.setValue(1)
        form.addRow("Remove this many videos:", self.index)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        remove_button = QPushButton("Remove", self)
        remove_button.clicked.connect(self.confirm)
        cancel_button = QPushButton("Cancel", self)
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(remove_button)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)

    def confirm(self) -> None:
        playlist_id = self.playlist_entry.text().strip()
        if not playlist_id:
            show_error(self, "Missing playlist", "No source playlist ID given.")
            return
        try:
            playlist = youtube.Playlist(playlist_id)
            if not playlist.verify():
                show_error(self, "Invalid playlist", "The entered playlist ID is invalid.")
                return
            success = True
            removed = 0
            for index, video in enumerate(playlist.yield_elements(["id"])):
                if index >= self.index.value():
                    break
                success = playlist.remove_video(video_playlist_id=video["id"]) and success
                removed += 1
        except Exception:
            handle_error(self, "Could not remove playlist entries")
            return

        if success:
            QMessageBox.information(self, "Success", f"Removed {removed} playlist entr{'y' if removed == 1 else 'ies'}.")
            self.accept()
        else:
            show_error(self, "Removal failed", "Some playlist entries could not be removed.")


class DownloadChannelIconDialog(LoggedDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Download Channel Icon")
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.channel_entry = QLineEdit(self)
        form.addRow("Channel ID / URL:", self.channel_entry)
        self.dimensions = QSpinBox(self)
        self.dimensions.setRange(0, 5000)
        self.dimensions.setValue(900)
        form.addRow("Image dimensions (pixels):", self.dimensions)

        location_layout = QHBoxLayout()
        self.location_entry = QLineEdit(self)
        self.location_entry.setReadOnly(True)
        self.location_entry.setPlaceholderText("Select a download folder")
        location_layout.addWidget(self.location_entry)
        browse_button = QPushButton("Select Location", self)
        browse_button.clicked.connect(self.select_location)
        location_layout.addWidget(browse_button)
        form.addRow("Download location:", location_layout)
        layout.addLayout(form)

        self.download_button = QPushButton("Download Image", self)
        self.download_button.setEnabled(False)
        self.download_button.clicked.connect(self.download)
        self.channel_entry.textChanged.connect(self._update_enabled)
        self.location_entry.textChanged.connect(self._update_enabled)
        layout.addWidget(self.download_button)
        cancel_button = QPushButton("Close", self)
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(cancel_button)

    def _update_enabled(self) -> None:
        self.download_button.setEnabled(bool(self.channel_entry.text().strip() and self.location_entry.text()))

    def select_location(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select download location")
        if path:
            self.location_entry.setText(path)

    def download(self) -> None:
        try:
            channel = youtube.Channel(self.channel_entry.text().strip())
            if not channel.verify():
                show_error(self, "Invalid channel", "The Channel ID / URL could not be verified.")
                return
            url = channel.get_profile_image(self.dimensions.value())
            destination = os.path.join(self.location_entry.text(), channel.id + ".jpg")
            wget.download(url, destination)
        except Exception:
            handle_error(self, "Could not download the channel icon")
            return
        QMessageBox.information(self, "Success", f"Channel icon saved to:\n{destination}")
        self.accept()


class AutoAdderWorker(QThread):
    progress = Signal(str, int, int)
    completed = Signal(bool, str)

    def __init__(self, paths: list[Path], stop_event: threading.Event) -> None:
        super().__init__()
        self.paths = paths
        self.stop_event = stop_event

    def run(self) -> None:
        try:
            for path in self.paths:
                for message, progress, total in auto_adder.process(path, self.stop_event):
                    self.progress.emit(message, progress, total)
        except auto_adder.ThreadStoppedError:
            self.completed.emit(False, "Auto adder was cancelled.")
        except Exception as error:
            LOGGER.exception("Auto adder failed.")
            self.completed.emit(False, str(error))
        else:
            self.completed.emit(not self.stop_event.is_set(), "")


class AutoAdderRow(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._highlight_color = QColor(0, 0, 0, 0)
        self._highlight_animation = QVariantAnimation(self)
        self._highlight_animation.setDuration(200)
        self._highlight_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._highlight_animation.valueChanged.connect(self._update_highlight_color)

    def set_hovered(self, hovered: bool) -> None:
        if self.property("hovered") == hovered:
            return
        self.setProperty("hovered", hovered)
        self.style().unpolish(self)
        self.style().polish(self)

        start_color = QColor(self._highlight_color)
        end_color = self.palette().color(QPalette.ColorRole.Highlight) if hovered else QColor(start_color)
        if not hovered:
            end_color.setAlpha(0)
        self._highlight_animation.stop()
        self._highlight_animation.setStartValue(start_color)
        self._highlight_animation.setEndValue(end_color)
        self._highlight_animation.start()

    def _update_highlight_color(self, color: QColor) -> None:
        self._highlight_color = color
        self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._highlight_color.alpha() == 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._highlight_color)
        painter.drawRoundedRect(self.rect(), 3, 3)


class AutoAdderPanel(QWidget):
    def __init__(self, parent: QWidget, run_directly: bool = False) -> None:
        super().__init__(parent)
        self.stop_event = threading.Event()
        self.worker: AutoAdderWorker | None = None
        self.run_directly = run_directly
        self.close_when_done = False
        self._last_run_success = False
        self.path_indices: dict[int, Path]
        self.index_padding_digits: int = 4
        "Defines, how many digits the index should have in filenames"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        self.adders_scroll = QScrollArea(self)
        self.adders_scroll.setWidgetResizable(True)
        self.adders_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.adders_content = QWidget(self.adders_scroll)
        self.adders_layout = QVBoxLayout(self.adders_content)
        self.adders_layout.setContentsMargins(4, 4, 4, 4)
        self.adders_layout.setSpacing(6)
        self.adders_layout.addStretch()
        self.empty_state_label = QLabel("No auto adders found. Start by creating one!", self.adders_content)
        empty_state_font = self.empty_state_label.font()
        empty_state_font.setItalic(True)
        self.empty_state_label.setFont(empty_state_font)
        self.empty_state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.adders_scroll.setWidget(self.adders_content)
        for widget in (self.adders_scroll.viewport(), self.adders_content):
            widget.setMouseTracking(True)
            widget.installEventFilter(self)
        layout.addWidget(self.adders_scroll, 1)

        divider = QFrame(self)
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(divider)
        self.progress_area = QWidget(self)
        progress_layout = QVBoxLayout(self.progress_area)
        progress_layout.setContentsMargins(4, 2, 4, 2)
        progress_layout.setSpacing(4)
        self.progress_status = QWidget(self.progress_area)
        status_layout = QVBoxLayout(self.progress_status)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(4)
        self.progress_label = QLabel("", self.progress_area)
        self.progress_label.setWordWrap(True)
        self.progress = QProgressBar(self.progress_area)
        self.progress.setTextVisible(False)
        status_layout.addWidget(self.progress_label)
        status_layout.addWidget(self.progress)
        progress_layout.addWidget(self.progress_status)
        self.progress_status.hide()
        self.exit_after_run_checkbox = QCheckBox("Exit after successful run", self.progress_area)
        self.exit_after_run_checkbox.setChecked(run_directly)
        progress_layout.addWidget(self.exit_after_run_checkbox)
        layout.addWidget(self.progress_area)
        divider = QFrame(self)
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(divider)

        self.adder_buttons: list[QPushButton] = []
        self.config_buttons: list[QPushButton] = []
        self.adder_rows: list[AutoAdderRow] = []
        self.adder_paths: list[Path] = []
        self._hovered_adder_row: AutoAdderRow | None = None
        self._hovered_swap_button: QPushButton | None = None

        controls = QHBoxLayout()
        add_button = QPushButton("Add new", self)
        add_button.clicked.connect(self.create_auto_adder)
        controls.addWidget(add_button)
        controls.addStretch()
        self.run_all_button = QPushButton("Run All", self)
        self.run_all_button.clicked.connect(self._run_all_or_cancel)
        controls.addWidget(self.run_all_button)
        layout.addLayout(controls)

        self.log_display = QPlainTextEdit(self)
        self.log_display.setReadOnly(True)
        self.log_display.setMaximumBlockCount(1000)
        self.log_display.hide()
        self.log_bridge = LogBridge(self)
        self.log_bridge.message.connect(self._show_log)
        self.log_handler = WindowLogHandler(self.log_bridge)
        logging.getLogger().addHandler(self.log_handler)

        self._reload()

        if run_directly:
            self.run_all_button.setEnabled(bool(self.adder_paths))
            QTimer.singleShot(0, self._start_direct_run)

    def create_auto_adder(self) -> None:
        dialog = CreateAutoAdderDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._reload()

    def configure_auto_adder(self, path: Path) -> None:
        if ConfigureAutoAdderDialog(path, self).exec() == QDialog.DialogCode.Accepted:
            self._reload()

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseMove:
            self._refresh_hovered_adder_row()
        elif event.type() == QEvent.Type.Leave:
            QTimer.singleShot(0, self._refresh_hovered_adder_row)
        if isinstance(watched, QPushButton) and watched.accessibleName() in (
            "Move auto-adder up",
            "Move auto-adder down",
        ):
            if event.type() == QEvent.Type.Enter:
                if self._hovered_swap_button is not watched:
                    if self._hovered_swap_button is not None:
                        self._set_swap_button_hovered(self._hovered_swap_button, False)
                    self._hovered_swap_button = watched
                    self._set_swap_button_hovered(watched, True)
            elif event.type() == QEvent.Type.Leave and self._hovered_swap_button is watched:
                self._set_swap_button_hovered(watched, False)
                self._hovered_swap_button = None
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
            and isinstance(watched, QWidget)
        ):
            row = watched if isinstance(watched, AutoAdderRow) else watched.parentWidget()
            if isinstance(row, AutoAdderRow) and row in self.adder_rows and (watched is row or isinstance(watched, QLabel)):
                if not self.worker or not self.worker.isRunning():
                    self.run_paths([self.adder_paths[self.adder_rows.index(row)]])
                return True
        if isinstance(watched, QWidget):
            row = watched if isinstance(watched, AutoAdderRow) else watched.parentWidget()
            if isinstance(row, AutoAdderRow) and row in self.adder_rows:
                if event.type() == QEvent.Type.Enter:
                    self._set_hovered_adder_row(row)
        return super().eventFilter(watched, event)

    def _refresh_hovered_adder_row(self) -> None:
        widget = QApplication.widgetAt(QCursor.pos())
        while widget is not None and not isinstance(widget, AutoAdderRow):
            widget = widget.parentWidget()
        self._set_hovered_adder_row(widget if widget in self.adder_rows else None)

    def _set_hovered_adder_row(self, row: AutoAdderRow | None) -> None:
        if row is self._hovered_adder_row:
            return
        if self._hovered_adder_row is not None:
            self._set_row_hovered(self._hovered_adder_row, False)
        self._hovered_adder_row = row
        if row is not None:
            self._set_row_hovered(row, True)

    @staticmethod
    def _set_row_hovered(row: AutoAdderRow, hovered: bool) -> None:
        row.set_hovered(hovered)

    @staticmethod
    def _set_swap_button_hovered(button: QPushButton, hovered: bool) -> None:
        if button.property("swapHovered") == hovered:
            return
        button.setProperty("swapHovered", hovered)
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()

    def _show_log(self, message: str) -> None:
        if not self.log_display.isVisible():
            layout = self.layout()
            if layout is None:
                raise RuntimeError("The auto-adder layout has not been initialized.")
            layout.addWidget(self.log_display)
            self.log_display.show()
        self.log_display.appendPlainText(message)

    def _reload(self) -> None:
        self._set_hovered_adder_row(None)
        self._hovered_swap_button = None
        self.adders_layout.removeWidget(self.empty_state_label)
        self.empty_state_label.hide()
        for row in self.adder_rows:
            self.adders_layout.removeWidget(row)
            row.deleteLater()
        self.adder_buttons.clear()
        self.config_buttons.clear()
        self.adder_rows.clear()
        self.adder_paths.clear()
        try:
            paths = sorted(path for path in AUTO_ADDER_PATH.iterdir() if path.is_file())
            self.path_indices = {}
            starting_index = 1
            ending_index = len(paths)
            for i, path in enumerate(paths, start=starting_index):
                settings = auto_adder.read_settings(path)
                self.path_indices[i] = path
                row = AutoAdderRow(self.adders_content)
                row.setObjectName("autoAdderRow")
                row.setStyleSheet('QWidget#autoAdderRow[hovered="true"] QLabel { color: palette(highlighted-text); }')
                row.setCursor(Qt.CursorShape.PointingHandCursor)
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(8, 4, 8, 4)
                name = QLabel(settings.global_settings.name, row)
                name.setCursor(Qt.CursorShape.PointingHandCursor)
                row_layout.addWidget(name, 1)

                config_button = QPushButton("⚙", row)
                config_button.setFixedSize(32, 32)
                config_button.setStyleSheet(AUTO_ADDER_ACTION_BUTTON_STYLE)
                config_button.setToolTip("Configure auto-adder")
                config_button.setAccessibleName("Configure auto-adder")
                config_button.clicked.connect(lambda _checked=False, item=path: self.configure_auto_adder(item))
                row_layout.addWidget(config_button)

                button = QPushButton("▶", row)
                button.setFixedSize(32, 32)
                button.setStyleSheet(AUTO_ADDER_ACTION_BUTTON_STYLE)
                button.setToolTip("Run auto-adder")
                button.setAccessibleName("Run auto-adder")
                button.clicked.connect(lambda _checked=False, item=path: self.run_paths([item]))
                row_layout.addWidget(button)

                swap_buttons_layout = QHBoxLayout()
                swap_buttons_layout.setContentsMargins(0, 0, 0, 0)
                swap_buttons_layout.setSpacing(0)

                swap_up_button = QPushButton("↑", row)
                swap_up_button.setFixedSize(32, 32)
                swap_up_button.setStyleSheet(
                    "QPushButton { border: 1px solid palette(mid); border-right: none; "
                    "border-top-left-radius: 4px; border-bottom-left-radius: 4px; "
                    "border-top-right-radius: 0; border-bottom-right-radius: 0; "
                    "background-color: palette(alternate-base); color: palette(button-text); }"
                    'QPushButton[swapHovered="true"] { background-color: palette(light); }'
                    "QPushButton:pressed { background-color: palette(mid); }"
                    "QPushButton:disabled { background-color: palette(alternate-base); color: palette(midlight); }"
                    "QPushButton:focus { border-color: palette(highlight); }"
                )
                swap_up_button.setToolTip("Move up")
                swap_up_button.setAccessibleName("Move auto-adder up")
                if i == starting_index:
                    swap_up_button.setDisabled(True)
                swap_up_button.clicked.connect(lambda _checked=False, index=i: self._swap_indices(index, index - 1))
                swap_buttons_layout.addWidget(swap_up_button)

                swap_down_button = QPushButton("↓", row)
                swap_down_button.setFixedSize(32, 32)
                swap_down_button.setStyleSheet(
                    "QPushButton { border: 1px solid palette(mid); border-left: none; "
                    "border-top-right-radius: 4px; border-bottom-right-radius: 4px; "
                    "border-top-left-radius: 0; border-bottom-left-radius: 0; "
                    "background-color: palette(alternate-base); color: palette(button-text); }"
                    'QPushButton[swapHovered="true"] { background-color: palette(light); }'
                    "QPushButton:pressed { background-color: palette(mid); }"
                    "QPushButton:disabled { background-color: palette(alternate-base); color: palette(midlight); }"
                    "QPushButton:focus { border-color: palette(highlight); }"
                )
                swap_down_button.setToolTip("Move down")
                swap_down_button.setAccessibleName("Move auto-adder down")
                if i == ending_index:
                    swap_down_button.setDisabled(True)
                swap_down_button.clicked.connect(lambda _checked=False, index=i: self._swap_indices(index, index + 1))
                swap_buttons_layout.addWidget(swap_down_button)
                row_layout.addLayout(swap_buttons_layout)

                for widget in (row, name, swap_up_button, swap_down_button, config_button, button):
                    widget.setMouseTracking(True)
                    widget.installEventFilter(self)
                self.adder_buttons.append(button)
                self.config_buttons.append(config_button)
                self.adder_rows.append(row)
                self.adder_paths.append(path)
                self.adders_layout.insertWidget(self.adders_layout.count() - 1, row)
            if not self.adder_paths:
                self.adders_layout.insertWidget(0, self.empty_state_label)
                self.empty_state_label.show()
        except Exception:
            handle_error(self, "Could not load auto-adder configurations")

    def _start_direct_run(self) -> None:
        if not self.adder_paths:
            QMessageBox.information(self, "No auto adders", "There are no auto adders to run.")
            return
        self.run_paths(self.adder_paths)

    def _run_all_or_cancel(self) -> None:
        if self.worker and self.worker.isRunning():
            self.stop_event.set()
            self.run_all_button.setText("Cancelling...")
            self.run_all_button.setEnabled(False)
            return
        self.run_paths(self.adder_paths)

    def run_paths(self, paths: list[Path]) -> None:
        if not paths:
            return
        self.stop_event = threading.Event()
        self._set_running(True)
        self.worker = AutoAdderWorker(paths, self.stop_event)
        self.worker.progress.connect(self._update_progress)
        self.worker.completed.connect(self._complete)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    def _set_running(self, running: bool) -> None:
        for button in self.adder_buttons:
            button.setEnabled(not running)
        for button in self.config_buttons:
            button.setEnabled(not running)
        self.run_all_button.setEnabled(True)
        self.run_all_button.setText("Cancel" if running else "Run All")
        self.progress_status.setVisible(running)

    def _update_progress(self, message: str, current: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(min(current + 1, max(total, 1)))
        msg = f"{current + 1} / {total} - {message.replace(chr(10), ' ')}"
        self.progress_label.setText(msg)
        print(msg)

    def _complete(self, success: bool, error: str) -> None:
        self._set_running(False)
        self._last_run_success = success
        if error and error != "Auto adder was cancelled." and not self.close_when_done:
            show_error(self, "Auto adder failed", error)
        self.progress_label.setText(error or "Finished.")

    def _worker_finished(self) -> None:
        if self._last_run_success and self.exit_after_run_checkbox.isChecked():
            self.window().close()
        elif self._last_run_success and not self.close_when_done:
            QMessageBox.information(self, "Success", "Auto adder finished successfully.")
        if self.close_when_done:
            self.close_when_done = False
            self.window().close()

    def _swap_indices(self, index_a: int, index_b: int) -> None:
        """Swaps the auto-adder order of two indices from the GUI."""

        def has_number_prefix(path: Path) -> bool:
            try:
                int(path.name.split("-")[0][: self.index_padding_digits])
                return True
            except ValueError, IndexError:
                return False

        def get_new_name(path: Path, new_index: int) -> str:
            new_index_zfilled = str(new_index).zfill(self.index_padding_digits)
            if has_number_prefix(path):
                return f"{new_index_zfilled}-{path.name[self.index_padding_digits + 1:]}"  # +1 for the DASH thats in the filename
            return f"{new_index_zfilled}-{path.name}"

        file_a = self.path_indices[index_a]
        file_b = self.path_indices[index_b]
        file_a_newname = get_new_name(file_a, index_b)
        file_b_newname = get_new_name(file_b, index_a)

        file_a_newpath = file_a.with_name(file_a_newname)
        file_b_newpath = file_b.with_name(file_b_newname)
        file_a.rename(file_a_newpath)
        file_b.rename(file_b_newpath)

        self._reload()

    @override
    def closeEvent(self, event: Any) -> None:
        if self.worker and self.worker.isRunning():
            self.stop_event.set()
            self.run_all_button.setText("Cancelling...")
            self.run_all_button.setEnabled(False)
            event.ignore()
            return
        logging.getLogger().removeHandler(self.log_handler)
        event.accept()

    def shutdown(self) -> None:
        logging.getLogger().removeHandler(self.log_handler)


class CreateAutoAdderDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create Auto Adder")
        self.setMinimumSize(640, 0)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.filename = QLineEdit(self)
        form.addRow("Filename:", self.filename)
        self.display_name = QLineEdit(self)
        form.addRow("Display name:", self.display_name)
        self.target_playlist = QLineEdit(self)
        form.addRow("Target playlist:", self.target_playlist)
        self.selector = QComboBox(self)
        for label, value in VIDEO_FILTERS:
            self.selector.addItem(label, value)
        form.addRow("Video filter:", self.selector)
        layout.addLayout(form)
        self._add_buttons(layout, self.create_adder)

    def create_adder(self) -> None:
        filename = self.filename.text().strip()
        name = self.display_name.text().strip()
        target_id = self.target_playlist.text().strip()
        if not filename or not name or not target_id:
            show_error(self, "Missing fields", "Please fill in the filename, display name, and target playlist.")
            return
        if Path(filename).name != filename or filename in {".", ".."}:
            show_error(self, "Invalid filename", "Enter a filename without folder paths.")
            return
        filename = filename.removesuffix(".json") + ".json"
        path = AUTO_ADDER_PATH / filename
        if path.exists():
            show_error(self, "Filename exists", "Choose a filename that does not already exist.")
            return
        try:
            playlist = youtube.Playlist(target_id)
            if not playlist.verify():
                show_error(self, "Invalid playlist", "The target playlist entered is invalid.")
                return
            auto_adder.create(filename, name, playlist.id, self.selector.currentData())
        except Exception:
            handle_error(self, "Could not create auto adder")
            return
        QMessageBox.information(self, "Success", "New auto adder successfully created.")
        self.accept()

    def _add_buttons(self, layout: QVBoxLayout, action: Callable[[], None]) -> None:
        buttons = QHBoxLayout()
        confirm = QPushButton("Create", self)
        confirm.clicked.connect(action)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(confirm)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)


class ConfigureAutoAdderDialog(QDialog):
    def __init__(self, filepath: Path, parent: QWidget) -> None:
        super().__init__(parent)
        self.setMinimumWidth(600)
        self.filepath = filepath
        self.old_config = auto_adder.read_settings(filepath)
        self.new_config = self.old_config.model_copy(deep=True)
        self.setWindowTitle(f"Configure: {self.old_config.global_settings.name}")

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b><u>General config</u></b>", self))
        form = QFormLayout()
        self.name = QLineEdit(self.old_config.global_settings.name, self)
        form.addRow("Display name:", self.name)
        self.target = QLineEdit(self.old_config.global_settings.target_playlist_id, self)
        form.addRow("Target playlist:", self.target)
        self.selector = QComboBox(self)
        for label, value in VIDEO_FILTERS:
            self.selector.addItem(label, value)
        self.selector.setCurrentIndex(self.selector.findData(self.old_config.global_settings.selector))
        form.addRow("Video filter:", self.selector)
        layout.addLayout(form)

        divider = QFrame(self)
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(divider)

        layout.addWidget(QLabel("<b><u>Add channel</u></b>", self))
        channel_form = QFormLayout()
        self.channel_id = QLineEdit(self)
        channel_form.addRow("Channel ID / URL:", self.channel_id)
        self.channel_name = QLineEdit(self)
        channel_form.addRow("Channel name:", self.channel_name)
        self.channel_filter = QComboBox(self)
        for label, value in VIDEO_FILTERS:
            self.channel_filter.addItem(label, value)
        channel_form.addRow("Video filter:", self.channel_filter)
        layout.addLayout(channel_form)

        self.video_mode = QComboBox(self)
        self.video_mode.addItem("Add new videos", "new")
        self.video_mode.addItem("Add all videos", "all")
        channel_form.addRow("Videos to add:", self.video_mode)

        add_channel = QPushButton("Add channel", self)
        add_channel.clicked.connect(self.add_channel_to_config)
        layout.addWidget(add_channel)
        layout.addWidget(divider)

        buttons = QHBoxLayout()
        save_back = QPushButton("Save", self)
        save_back.clicked.connect(self.save)
        buttons.addWidget(save_back)
        layout.addLayout(buttons)

    def add_channel_to_config(self) -> None:
        channel_id = self.channel_id.text().strip()
        channel_name = self.channel_name.text().strip()
        if not channel_id or not channel_name:
            show_error(self, "Missing fields", "Enter both a channel ID/URL and a channel name.")
            return
        try:
            channel = youtube.Channel(channel_id)
            if not channel.verify():
                show_error(self, "Invalid channel", "The channel ID / URL could not be verified.")
                return
            if channel.id in self.new_config.channels:
                show_error(self, "Channel exists", "This channel is already in the auto-adder.")
                return
            selector = self.channel_filter.currentData()
            seen_ids = (
                list(
                    channel.list_uploads(
                        size=config.kept_video_ids,
                        full_videos_only=selector == "full_videos_only",
                        livestreams_only=selector == "livestreams_only",
                        shorts_only=selector == "shorts_only",
                    )
                )
                if self.video_mode.currentData() == "new"
                else []
            )
            self.new_config.channels[channel.id] = auto_adder.SettingsChannels(
                channel_name=channel_name,
                seen_video_ids=seen_ids,
                settings=auto_adder.PerChannelSettings(selector=selector),
            )
        except Exception:
            handle_error(self, "Could not add channel")
            return
        self.channel_id.clear()
        self.channel_name.clear()
        QMessageBox.information(self, "Channel added", "The channel will be saved with the auto-adder configuration.")

    def _save(self) -> bool:
        name = self.name.text().strip()
        target_id = self.target.text().strip()
        if not name or not target_id:
            show_error(self, "Missing fields", "Display name and target playlist are required.")
            return False
        try:
            target = youtube.Playlist(target_id)
            if not target.verify():
                show_error(self, "Invalid playlist", "The target playlist could not be verified.")
                return False
            self.new_config.global_settings.name = name
            self.new_config.global_settings.target_playlist_id = target.id
            self.new_config.global_settings.selector = self.selector.currentData()
            auto_adder.write_settings(self.filepath, self.new_config)
        except Exception:
            handle_error(self, "Could not save auto-adder configuration")
            return False
        return True

    def save(self) -> None:
        if self._save():
            self.accept()
