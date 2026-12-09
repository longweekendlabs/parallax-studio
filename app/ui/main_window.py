from pathlib import Path

from PySide6.QtCore import QElapsedTimer, Qt, QTimer, QRectF, QPointF, QSize, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetricsF, QImage, QKeySequence, QPainter, QBrush, QLinearGradient, QPen, QPolygonF
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStatusBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import dataclasses as _dc
import time
from collections import deque

from app.core.animator import loop_phase, motion_amplitude
import cv2
import numpy as np

from app.core.compositor import composite_animated_layers, composite_layers
from app.core.depth import (
    auto_depth,
    blur_depth,
    clear_depth,
    depth_to_qimage,
    ensure_depth_map,
    invert_depth,
    paint_depth,
    push_depth_undo,
    redo_depth,
    paint_hold,
    relax_paint_folds,
    touch_depth,
    undo_depth,
)
from app.core import body_model, depth_model
from app.core.layer import Layer, is_supported_image, load_layer
from app.core.project import ProjectSerializer
from app.ui.canvas import CanvasPanel
from app.ui.about_dialog import AboutDialog
from app.ui import lwl_support
from app.ui.controls import BrushSettings, ControlsPanel, MotionSettings
from app.ui.help_dialog import QuickHelpDialog
from app.ui.layer_panel import LayerPanel
from app.ui.depth_model_dialog import DepthModelDialog
from app.ui.model_panel import missing_models
from app.ui.settings_dialog import SettingsDialog
from app.ui.shortcuts_dialog import ShortcutsDialog
from app.ui.theme import (
    C_ACCENT,
    C_BORDER,
    C_BORDER_SOFT,
    C_EXPORT,
    C_PANEL_BG,
    C_RAISED_PANEL,
    C_TEXT_MAIN,
    C_TEXT_MUTED,
    C_TEXT_SECONDARY,
    C_WINDOW_BG,
)
from app.ui.export_dialog import ExportDialog
from app.ui.timeline import FpsSelector, TimelineStrip
from app.version import __app_name__, __org_name__, __version__
from app.utils.paths import ensure_app_dirs
from app.utils.file_dialogs import open_images, open_project_or_image, save_project
from app.utils.settings import AppSettings, load_settings, save_settings
from app.utils.status import StatusController, StatusLevel, StatusMessage


class LogoWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(42, 42)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        grad = QLinearGradient(QPointF(4, 4), QPointF(38, 38))
        grad.setColorAt(0, QColor(C_ACCENT))
        grad.setColorAt(1, QColor("#167F77"))
        p.setBrush(QBrush(grad))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(4, 4, 30, 34), 4, 4)

        p.setBrush(QColor("#091013"))
        p.drawRect(QRectF(15, 12, 6, 22))

        p.setBrush(QColor(C_ACCENT))
        p.drawPie(QRectF(15, 5, 24, 24), -90 * 16, 180 * 16)

        p.setBrush(QColor("#0B1014"))
        p.drawPie(QRectF(21, 11, 12, 12), -90 * 16, 180 * 16)


class BrandWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(42)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        title_font = QFont("Inter", 17)
        title_font.setWeight(QFont.Weight.DemiBold)
        brand_font = QFont("Inter", 9)
        brand_font.setWeight(QFont.Weight.Medium)
        title_metrics = QFontMetricsF(title_font)
        brand_metrics = QFontMetricsF(brand_font)
        width = int(
            title_metrics.horizontalAdvance(__app_name__)
            + 16
            + brand_metrics.horizontalAdvance(f"by Long Weekend Labs  v{__version__}")
        )
        return QSize(width, 42)

    def minimumSizeHint(self):
        # Only the name and version are essential. The byline is dropped when
        # the bar is tight rather than letting the whole line be chopped
        # mid-word, which is what it did at the default window width: 143px of
        # the 354 it wanted.
        title_font = QFont("Inter", 17)
        title_font.setWeight(QFont.Weight.DemiBold)
        version_font = QFont("Inter", 9)
        version_font.setWeight(QFont.Weight.Medium)
        width = int(
            QFontMetricsF(title_font).horizontalAdvance(__app_name__)
            + 10
            + QFontMetricsF(version_font).horizontalAdvance(f"v{__version__}")
        )
        return QSize(width, 42)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        title_font = QFont("Inter", 17)
        title_font.setWeight(QFont.Weight.DemiBold)
        brand_font = QFont("Inter", 9)
        brand_font.setWeight(QFont.Weight.Medium)

        title_metrics = QFontMetricsF(title_font)
        brand_metrics = QFontMetricsF(brand_font)

        baseline_y = 26
        title_x = 0
        title_width = title_metrics.horizontalAdvance(__app_name__)

        p.setFont(title_font)
        p.setPen(QColor(C_TEXT_MAIN))
        p.drawText(QPointF(title_x, baseline_y), __app_name__)

        # Byline first if it fits, version alone if it does not.
        full = f"by {__org_name__}  v{__version__}"
        short = f"v{__version__}"
        available = self.width() - title_width - 16
        suffix = full if brand_metrics.horizontalAdvance(full) <= available else short

        p.setFont(brand_font)
        p.setPen(QColor(145, 161, 173, 165))
        brand_y = baseline_y - (title_metrics.ascent() - brand_metrics.ascent()) * 0.22
        p.drawText(QPointF(title_width + 16, brand_y), suffix)
        p.end()


class IconButton(QPushButton):
    def __init__(self, icon: str, label: str, width: int = 108, tooltip: str = "", parent=None):
        super().__init__(f"{icon}  {label}", parent)
        self.setFixedSize(width, 44)
        self.setCursor(Qt.PointingHandCursor)
        if tooltip:
            self.setToolTip(tooltip)
        self.setStyleSheet(
            f"""
            QPushButton {{
                background: transparent;
                border: none;
                border-radius: 8px;
                color: {C_TEXT_MAIN};
                font-size: 15px;
                text-align: left;
                padding-left: 14px;
            }}
            QPushButton:hover {{
                background: {C_RAISED_PANEL};
            }}
            """
        )


class PreviewButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__("▶  Preview 24fps  ⌄", parent)
        self.setFixedSize(194, 44)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Play the live parallax preview after the selected layer has painted depth variation")
        self.setStyleSheet(
            f"""
            QPushButton {{
                background: #0E151C;
                border: 1px solid {C_BORDER};
                border-radius: 8px;
                color: {C_TEXT_MAIN};
                font-size: 15px;
                padding: 0 16px;
            }}
            QPushButton:hover {{
                border-color: {C_ACCENT}88;
            }}
            """
        )


class ExportButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__("⇧  Export MP4", parent)
        self.setFixedSize(168, 44)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Export the current parallax animation as MP4 or GIF")
        self.setObjectName("exportBtn")
        self.setStyleSheet(
            f"""
            QPushButton {{
                background: {C_EXPORT};
                border: none;
                border-radius: 8px;
                color: #1D1204;
                font-size: 15px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background: #FFC979;
            }}
            """
        )


class TopBar(QWidget):
    aboutRequested = Signal()
    helpRequested = Signal()
    shortcutsRequested = Signal()
    settingsRequested = Signal()
    modelsRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(78)
        self.setStyleSheet(
            f"background: #090F13; border-bottom: 1px solid {C_BORDER_SOFT};"
        )
        self._build()

    def _build(self):
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 0, 46, 0)
        row.setSpacing(12)

        row.addWidget(LogoWidget())
        row.addWidget(BrandWidget())

        row.addStretch(1)
        self.new_button = IconButton("⌘", "New", 96, "Start a new Parallax Studio project")
        self.open_button = IconButton("▰", "Open", 104, "Open a .parlx project or import an image")
        self.save_button = IconButton("▣", "Save", 100, "Save the current project as a .parlx file")
        self.undo_button = IconButton("↶", "Undo", 106, "Undo the last depth paint or layer transform")
        self.redo_button = IconButton("↷", "Redo", 106, "Redo the last undone depth paint or layer transform")
        self.reset_button = IconButton("↺", "Reset", 112, "Clear the current scene and return to the welcome state")
        row.addWidget(self.new_button)
        row.addWidget(self.open_button)
        row.addWidget(self.save_button)
        row.addWidget(self.undo_button)
        row.addWidget(self.redo_button)
        row.addWidget(self.reset_button)
        row.addStretch(2)
        self.fps_selector = FpsSelector()
        self.fps_selector.setToolTip(
            "Preview playback rate. Matches the export frame rates so the preview "
            "can be judged at the rate the file will be rendered at."
        )
        self.fps_selector.setFixedWidth(128)
        row.addWidget(self.fps_selector)
        row.addSpacing(6)
        self.preview_button = PreviewButton()
        row.addWidget(self.preview_button)
        row.addSpacing(8)
        self.export_button = ExportButton()
        row.addWidget(self.export_button)
        row.addSpacing(4)
        self.more_button = QToolButton()
        self.more_button.setText("☰")
        self.more_button.setToolTip("More options")
        self.more_button.setFixedSize(38, 44)
        self.more_button.setCursor(Qt.PointingHandCursor)
        self.more_button.setStyleSheet(
            f"""
            QToolButton {{
                background: transparent;
                border: none;
                border-radius: 8px;
                color: {C_TEXT_SECONDARY};
                font-size: 20px;
                font-weight: 700;
            }}
            QToolButton:hover {{
                background: {C_RAISED_PANEL};
                color: {C_TEXT_MAIN};
            }}
            """
        )
        self.more_button.clicked.connect(self._show_more_menu)
        row.addWidget(self.more_button)

    def _show_more_menu(self):
        menu = QMenu(self)
        menu.addAction("Settings...", self.settingsRequested.emit)
        menu.addAction("Models...", self.modelsRequested.emit)
        menu.addSeparator()
        menu.addAction("Quick Help", self.helpRequested.emit)
        menu.addAction("Keyboard Shortcuts", self.shortcutsRequested.emit)
        menu.addSeparator()
        menu.addAction("About Parallax Studio", self.aboutRequested.emit)
        menu.addSeparator()
        release_notes = menu.addAction("Release Notes")
        release_notes.setEnabled(False)
        updates = menu.addAction("Check for Updates")
        updates.setEnabled(False)
        menu.exec(self.more_button.mapToGlobal(self.more_button.rect().bottomRight()))


def _copy_step(step: tuple) -> tuple:
    """A depth undo step with its arrays copied."""
    return tuple(value.copy() if isinstance(value, np.ndarray) else value for value in step)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        ensure_app_dirs()
        self.settings: AppSettings = load_settings()
        self.status_controller = StatusController(self)
        self.layers: list[Layer] = []
        self.selected_layer_id: str | None = None
        self.current_project_path: Path | None = None
        self.brush_settings = BrushSettings()
        self.motion_settings = MotionSettings()
        self._last_paint_point: tuple[int, int] | None = None
        self._undo_actions: list[tuple] = []
        self._redo_actions: list[tuple] = []
        self._active_transform_before: tuple[str, int, int, float] | None = None
        self._preview_playing = True
        self._paused_elapsed = 0.0
        self._frame_times: deque[float] = deque()
        self._overlay_dirty = True
        self._proxy_cache = {}
        self._amplitude_key: tuple | None = None
        self._amplitude_value: float = 1.0
        self._preview_user_paused = False
        self._last_preview_ready = False
        self._preview_paused_for_paint = False
        self._depth_painting = False
        self._elapsed = QElapsedTimer()
        self._elapsed.start()
        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._tick_preview)
        # Slider drags emit valueChanged dozens of times a second. Rendering one
        # frame per signal saturates the GUI thread, so repaints are coalesced
        # onto this single-shot timer instead.
        self._preview_refresh_timer = QTimer(self)
        self._preview_refresh_timer.setSingleShot(True)
        self._preview_refresh_timer.timeout.connect(self._render_preview_frame)
        self._overlay_refresh_timer = QTimer(self)
        self._overlay_refresh_timer.setSingleShot(True)
        self._overlay_refresh_timer.timeout.connect(self._redraw_depth_overlay)
        self.setWindowTitle(__app_name__)
        self.setMinimumSize(1280, 820)
        self.resize(self.settings.window_width, self.settings.window_height)
        self._build()
        self._build_actions()
        self._connect_status()
        self._update_window_title()

    def _update_window_title(self):
        title = f"{__app_name__} v{__version__}"
        if self.current_project_path:
            title += f" — {self.current_project_path.name}"
        else:
            title += " — Unsaved Project"
        self.setWindowTitle(title)

    def _add_recent_project(self, path: Path):
        path_str = str(path.absolute())
        if path_str in self.settings.recent_projects:
            self.settings.recent_projects.remove(path_str)
        self.settings.recent_projects.insert(0, path_str)
        self.settings.recent_projects = self.settings.recent_projects[:10]
        save_settings(self.settings)
        self._update_recent_menu()

    def _update_recent_menu(self):
        self.recent_menu.clear()
        if not self.settings.recent_projects:
            self.recent_menu.addAction("No Recent Projects").setEnabled(False)
            return

        for path_str in self.settings.recent_projects:
            path = Path(path_str)
            action = QAction(path.name, self)
            action.setData(path_str)
            action.triggered.connect(lambda checked=False, p=path: self._open_project_at_path(p))
            self.recent_menu.addAction(action)

        self.recent_menu.addSeparator()
        clear_action = QAction("Clear Recent Projects", self)
        clear_action.triggered.connect(self._clear_recent_projects)
        self.recent_menu.addAction(clear_action)

    def _clear_recent_projects(self):
        self.settings.recent_projects.clear()
        save_settings(self.settings)
        self._update_recent_menu()

    def _build(self):
        central = QWidget()
        central.setStyleSheet(f"background: {C_WINDOW_BG};")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.top_bar = TopBar()
        root.addWidget(self.top_bar)

        body = QHBoxLayout()
        body.setContentsMargins(16, 18, 16, 12)
        body.setSpacing(14)

        self.layer_panel = LayerPanel()
        body.addWidget(self.layer_panel)
        self.canvas = CanvasPanel()
        body.addWidget(self.canvas, stretch=1)
        self.controls = ControlsPanel()
        body.addWidget(self.controls)

        root.addLayout(body, stretch=1)
        # Deliberately not in the layout. The transport bar is kept as an
        # object so the time and ready-state calls dotted around still have
        # something to talk to, but it is not shown: nobody asked for a video
        # timeline in this app. The frame-rate selector that used to live on it
        # is in the top bar instead.
        self.timeline = TimelineStrip()
        self.timeline.hide()

        status_bar = QStatusBar()
        status_bar.setFixedHeight(24)
        status_bar.setStyleSheet(
            f"""
            QStatusBar {{
                background: #090F13;
                border-top: 1px solid {C_BORDER_SOFT};
                color: {C_TEXT_MUTED};
                font-family: 'JetBrains Mono', 'SF Mono', monospace;
                font-size: 11px;
            }}
            """
        )
        self.setStatusBar(status_bar)
        lwl_support.configure(__app_name__, C_ACCENT)
        self.support_heart = lwl_support.SupportHeart(self._show_about_dialog, self)
        status_bar.addPermanentWidget(self.support_heart)

        self.canvas.imageFilesDropped.connect(self._handle_dropped_images)
        self.canvas.unsupportedFilesDropped.connect(self._handle_unsupported_drop)
        self.canvas.depthPaintRequested.connect(self._paint_selected_depth)
        self.canvas.depthPaintFinished.connect(self._finish_depth_paint)
        self.canvas.layerMoveRequested.connect(self._move_selected_layer)
        self.canvas.layerResizeRequested.connect(self._resize_selected_layer)
        self.canvas.layerTransformStarted.connect(self._begin_transform_edit)
        self.canvas.layerTransformFinished.connect(self._finish_transform_edit)
        self.timeline.playRequested.connect(lambda: self._set_preview_playing(True))
        self.timeline.pauseRequested.connect(lambda: self._set_preview_playing(False))
        self.top_bar.fps_selector.changed.connect(self._set_preview_fps)
        self.layer_panel.addLayerRequested.connect(self._add_layers_from_picker)
        self.layer_panel.layerSelected.connect(self._select_layer)
        self.layer_panel.layerRemoveRequested.connect(self._remove_layer)
        self.layer_panel.layerVisibilityToggled.connect(self._toggle_layer_visibility)
        self.layer_panel.layerLockToggled.connect(self._toggle_layer_lock)
        self.layer_panel.layerMoveUpRequested.connect(self._move_layer_up)
        self.layer_panel.layerMoveDownRequested.connect(self._move_layer_down)
        self.layer_panel.layerReorderRequested.connect(self._reorder_layer)
        self.controls.brushSettingsChanged.connect(self._set_brush_settings)
        self.controls.motionSettingsChanged.connect(self._set_motion_settings)
        self.controls.clearDepthRequested.connect(self._clear_selected_depth)
        self.controls.invertDepthRequested.connect(self._invert_selected_depth)
        self.controls.blurDepthRequested.connect(self._blur_selected_depth)
        self.controls.autoDepthRequested.connect(lambda: self._auto_depth_selected(False))
        self.controls.portraitRequested.connect(lambda: self._portrait_selected("idle"))
        self.controls.flauntRequested.connect(lambda: self._portrait_selected("flaunt"))
        self.controls.bounceRequested.connect(lambda: self._portrait_selected("bounce"))
        self._push_brush_preview()
        self.timeline.set_time(0.0, 0.0)
        self.top_bar.fps_selector.set_value(self.motion_settings.preview_fps, emit=False)
        self._sync_preview_readiness()
        self._start_preview_timer()

    def _build_actions(self):
        menu_bar = self.menuBar()
        menu_bar.setNativeMenuBar(True)
        file_menu = menu_bar.addMenu("File")

        self.new_action = QAction("New Project", self)
        self.new_action.setShortcut(QKeySequence.New)
        self.new_action.triggered.connect(self._new_project)

        self.open_action = QAction("Open Project...", self)
        self.open_action.setShortcut(QKeySequence.Open)
        self.open_action.triggered.connect(self._open_project)

        self.save_action = QAction("Save", self)
        self.save_action.setShortcut(QKeySequence.Save)
        self.save_action.triggered.connect(self._save_project)

        self.save_as_action = QAction("Save As...", self)
        self.save_as_action.setShortcut(QKeySequence.SaveAs)
        self.save_as_action.triggered.connect(self._save_project_as)

        self.recent_menu = QMenu("Open Recent", self)
        self._update_recent_menu()

        self.add_layers_action = QAction("Add Image Layers...", self)
        self.add_layers_action.setShortcut(QKeySequence(Qt.Modifier.SHIFT | Qt.Key.Key_O))
        self.add_layers_action.triggered.connect(self._add_layers_from_picker)

        self.export_action = QAction("Export MP4...", self)
        self.export_action.setShortcut(QKeySequence("Ctrl+E"))
        self.export_action.triggered.connect(self._export_project)

        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self._undo_selected_depth)

        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.redo_action.triggered.connect(self._redo_selected_depth)

        self.reset_action = QAction("Reset Project", self)
        self.reset_action.triggered.connect(self._new_project)

        self.help_action = QAction("Quick Help", self)
        self.help_action.setShortcut(QKeySequence("F1"))
        self.help_action.triggered.connect(self._show_help_dialog)

        self.shortcuts_action = QAction("Keyboard Shortcuts", self)
        self.shortcuts_action.setShortcut(QKeySequence("Ctrl+/"))
        self.shortcuts_action.triggered.connect(self._show_shortcuts_dialog)

        for action in [
            self.new_action,
            self.open_action,
        ]:
            file_menu.addAction(action)

        file_menu.addMenu(self.recent_menu)
        file_menu.addSeparator()

        for action in [
            self.save_action,
            self.save_as_action,
            self.add_layers_action,
            self.export_action,
            self.undo_action,
            self.redo_action,
            self.reset_action,
            self.help_action,
            self.shortcuts_action,
        ]:
            file_menu.addAction(action)

        self.top_bar.new_button.clicked.connect(self.new_action.trigger)
        self.top_bar.open_button.clicked.connect(self.open_action.trigger)
        self.top_bar.save_button.clicked.connect(self.save_action.trigger)
        self.top_bar.undo_button.clicked.connect(self.undo_action.trigger)
        self.top_bar.redo_button.clicked.connect(self.redo_action.trigger)
        self.top_bar.reset_button.clicked.connect(self.reset_action.trigger)
        self.top_bar.export_button.clicked.connect(self.export_action.trigger)
        self.top_bar.preview_button.clicked.connect(self._toggle_preview)
        self.top_bar.aboutRequested.connect(self._show_about_dialog)
        self.top_bar.helpRequested.connect(self._show_help_dialog)
        self.top_bar.shortcutsRequested.connect(self._show_shortcuts_dialog)
        self.top_bar.settingsRequested.connect(self._show_settings_dialog)
        self.top_bar.modelsRequested.connect(self._show_models_dialog)
        self.addActions([
            self.new_action,
            self.open_action,
            self.save_action,
            self.save_as_action,
            self.add_layers_action,
            self.export_action,
            self.undo_action,
            self.redo_action,
            self.reset_action,
            self.help_action,
            self.shortcuts_action,
        ])

        # Keep the approved custom top bar visually dominant during the shell phase.
        menu_bar.hide()

    def _connect_status(self):
        self.status_controller.changed.connect(self._show_status)
        self.status_controller.info("Ready  ·  No project loaded")

    def _show_about_dialog(self):
        AboutDialog(self).exec()

    def _show_help_dialog(self):
        QuickHelpDialog(self).exec()

    def _show_shortcuts_dialog(self):
        ShortcutsDialog(self).exec()

    def _show_settings_dialog(self, page: str = "depth"):
        dialog = SettingsDialog(self.settings, self, page=page)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.settings = dialog.result_settings()
        save_settings(self.settings)
        self.status_controller.info("Settings saved")

    def _show_models_dialog(self):
        # Models are a Settings page now, not a window of their own.
        self._show_settings_dialog("models")

    def _show_status(self, message: StatusMessage):
        prefix = {
            StatusLevel.INFO: "",
            StatusLevel.WARNING: "Warning: ",
            StatusLevel.ERROR: "Error: ",
        }[message.level]
        self.statusBar().showMessage(prefix + message.text)

    def _new_project(self):
        self.layers.clear()
        self.selected_layer_id = None
        self.current_project_path = None
        self._undo_actions.clear()
        self._redo_actions.clear()
        self._active_transform_before = None
        self._last_paint_point = None
        self._preview_user_paused = False
        self._last_preview_ready = False
        self._depth_painting = False
        self._preview_paused_for_paint = False
        self._refresh_layers()
        self._update_window_title()
        self.status_controller.info("New project ready")

    def _remember_dir(self, path: str | Path):
        """Persist the folder a file came from, so the next dialog opens there.

        Written straight away rather than at shutdown: settings were only saved
        in closeEvent, so the folder was lost whenever the app did not exit
        cleanly.
        """
        folder = str(Path(path).parent)
        if folder and folder != self.settings.last_open_dir:
            self.settings.last_open_dir = folder
            save_settings(self.settings)

    def _open_project(self):
        path = open_project_or_image(self, "Open Project or Image", self.settings.last_open_dir)
        if path:
            file_path = Path(path)
            # Both branches, not just projects: opening an image is the common
            # case and it was the one that never recorded the folder.
            self._remember_dir(file_path)
            if file_path.suffix.lower() == ".parlx":
                self._open_project_at_path(file_path)
            else:
                self._import_image_paths([path])

    def _open_project_at_path(self, project_path: Path):
        self._remember_dir(project_path)
        try:
            with open(project_path, "r", encoding="utf-8") as f:
                content = f.read()
            layers, motion_settings, selected_id = ProjectSerializer.deserialize(content)
            self.layers = layers
            self.motion_settings = motion_settings
            self.selected_layer_id = selected_id
            self.current_project_path = project_path
            self.controls.set_motion_settings(self.motion_settings)
            self._add_recent_project(project_path)
            self._undo_actions.clear()
            self._redo_actions.clear()
            self._last_paint_point = None
            self._refresh_layers()
            self._update_window_title()
            self.status_controller.info(f"Opened project: {project_path.name}")
        except Exception as e:
            self.status_controller.error(f"Failed to open project: {str(e)}")

    def _save_project(self):
        if not self.current_project_path:
            self._save_project_as()
            return

        try:
            content = ProjectSerializer.serialize(self.layers, self.motion_settings, self.selected_layer_id)
            with open(self.current_project_path, "w", encoding="utf-8") as f:
                f.write(content)
            self._add_recent_project(self.current_project_path)
            self.status_controller.info(f"Saved project: {self.current_project_path.name}")
        except Exception as e:
            self.status_controller.error(f"Failed to save project: {str(e)}")

    def _save_project_as(self):
        path = save_project(self, "Save Project As", self.settings.last_open_dir)
        if not path:
            return

        project_path = Path(path)
        if project_path.suffix != ".parlx":
            project_path = project_path.with_suffix(".parlx")

        self._remember_dir(project_path)
        self.current_project_path = project_path
        self._save_project()
        self._update_window_title()

    def _export_project(self):
        if not self.layers:
            self.status_controller.warning("Add layers before exporting")
            return

        was_playing = self._preview_playing
        self._preview_timer.stop()

        dlg = ExportDialog(
            self.layers,
            self._preview_motion(),
            last_export_dir=self.settings.last_export_dir,
            parent=self,
            use_gpu=self.settings.gpu_export,
            use_nvenc=self.settings.gpu_encode,
        )
        dlg.exportCompleted.connect(self._on_export_completed)
        dlg.exec()

        if dlg.last_used_dir:
            self.settings.last_export_dir = dlg.last_used_dir
            save_settings(self.settings)

        if was_playing:
            self._elapsed.restart()
            self._start_preview_timer()

    def _on_export_completed(self, output_path: str) -> None:
        self.status_controller.info(f"Exported: {Path(output_path).name}")

    def _toggle_preview(self):
        self._set_preview_playing(not self._preview_playing)

    def _set_preview_playing(self, playing: bool, user_initiated: bool = True):
        if user_initiated:
            self._preview_user_paused = not playing
        if playing and not self._motion_preview_ready():
            self._preview_playing = False
            self._preview_timer.stop()
            self._sync_preview_readiness()
            self.status_controller.warning("Paint depth before previewing parallax motion")
            return

        self._preview_playing = playing
        self._sync_preview_readiness()
        if playing:
            self._elapsed.restart()
            self._start_preview_timer()
            self.status_controller.info("Preview playing")
        else:
            # Freeze the phase so tweaking sliders while paused re-renders the
            # frame the user is looking at instead of jumping along the loop.
            self._paused_elapsed = self._elapsed.elapsed() / 1000
            self._preview_timer.stop()
            self._refresh_layers(refresh_panel=False)
            self.status_controller.info("Preview paused")

    def _handle_dropped_images(self, paths: list[str]):
        self._import_image_paths(paths)

    def _handle_unsupported_drop(self, paths: list[str]):
        count = len(paths)
        noun = "file" if count == 1 else "files"
        self.status_controller.warning(f"Ignored {count} unsupported dropped {noun}")

    def _add_layers_from_picker(self):
        files = open_images(self, "Add Image Layers", self.settings.last_open_dir)
        if files:
            self._remember_dir(files[0])
            self._import_image_paths(files)

    def _import_image_paths(self, paths: list[str]):
        supported = [path for path in paths if is_supported_image(path)]
        unsupported_count = len(paths) - len(supported)
        imported: list[Layer] = []
        errors: list[str] = []

        for path in supported:
            try:
                imported.append(load_layer(path))
            except ValueError as exc:
                errors.append(str(exc))

        if imported:
            before = self._project_snapshot()
            first_import = not self.layers
            sel = self._selected_layer()
            src = sel if sel is not None else None
            for layer in imported:
                if first_import and layer is imported[0]:
                    layer.locked = True
                layer.intensity = src.intensity if src else self.motion_settings.layer_intensity
                layer.movement_strength = src.movement_strength if src else self.motion_settings.movement_strength
                layer.zoom_strength = src.zoom_strength if src else self.motion_settings.zoom_strength
                layer.motion_scale_x = src.motion_scale_x if src else self.motion_settings.motion_scale_x
                layer.motion_scale_y = src.motion_scale_y if src else self.motion_settings.motion_scale_y
                layer.focus_depth = src.focus_depth if src else self.motion_settings.focus_depth
                layer.global_intensity = src.global_intensity if src else self.motion_settings.global_intensity
                layer.duration = src.duration if src else self.motion_settings.duration
                layer.loop_type = src.loop_type if src else self.motion_settings.loop_type
            self.layers.extend(imported)
            self.selected_layer_id = imported[-1].id
            self._last_paint_point = None
            self._refresh_layers()
            after = self._project_snapshot()
            self._record_project_action(before, after, "Imported layers")

        if unsupported_count:
            self.status_controller.warning(f"Ignored {unsupported_count} unsupported file(s)")
        elif errors:
            self.status_controller.error(errors[0])
        elif imported:
            count = len(imported)
            noun = "layer" if count == 1 else "layers"
            self.status_controller.info(f"Imported {count} {noun}")

    def _refresh_layers(self, refresh_panel: bool = True, update_preview: bool = True):
        if self.layers and self.selected_layer_id not in {layer.id for layer in self.layers}:
            self.selected_layer_id = self.layers[-1].id

        selected_layer = self._selected_layer()
        if selected_layer is not None:
            self.controls.set_selected_layer_motion(selected_layer, selected_layer.locked)
            # The ring is measured against the composite, and both the brush
            # size and the preview scale depend on which image is loaded.
            self._push_brush_preview()
        selected_visible = selected_layer is not None and selected_layer.visible
        if selected_visible:
            ensure_depth_map(selected_layer)
        composite = composite_layers(self._preview_layers())
        if refresh_panel:
            self.layer_panel.set_layers(self.layers, self.selected_layer_id)
        self.canvas.set_composite(
            composite,
            selected_layer.name if selected_layer else "",
        )
        self.canvas.set_depth_overlay(self._depth_overlay_for_selected(composite, selected_layer))
        self._overlay_dirty = False
        duration = selected_layer.duration if selected_layer is not None else self.motion_settings.duration
        self.timeline.set_time(0.0, duration if self.layers else 0.0)
        self._sync_preview_readiness()
        # Push selection bounding box to canvas for move/resize handles
        if selected_visible and composite is not None:
            offset = self._composite_layer_offset(composite, selected_layer)
            if offset is not None:
                preview = self._preview_scale()
                sw = max(1, int(selected_layer.image.width() * selected_layer.scale * preview))
                sh = max(1, int(selected_layer.image.height() * selected_layer.scale * preview))
                self.canvas.set_selected_layer_bounds(
                    (offset[0], offset[1], sw, sh),
                    selected_layer.scale,
                    locked=bool(selected_layer.locked),
                )
            else:
                self.canvas.set_selected_layer_bounds(None)
        else:
            self.canvas.set_selected_layer_bounds(None)
        if update_preview and self._preview_playing:
            self._tick_preview()

    def _selected_layer(self) -> Layer | None:
        if self.selected_layer_id is None:
            return None
        return next((layer for layer in self.layers if layer.id == self.selected_layer_id), None)

    @staticmethod
    def _layer_has_depth_motion(layer: Layer | None) -> bool:
        if layer is None or layer.depth_map is None:
            return False
        try:
            return float(layer.depth_map.max() - layer.depth_map.min()) > 0.005
        except ValueError:
            return False

    def _motion_preview_ready(self) -> bool:
        selected = self._selected_layer()
        return selected is not None and selected.visible and self._layer_has_depth_motion(selected)

    def _sync_preview_readiness(self):
        has_layer = bool(self.layers)
        ready = self._motion_preview_ready()
        self.controls.set_motion_ready(has_layer, ready)
        self.timeline.set_preview_ready(ready)

        if ready and not self._last_preview_ready and not self._preview_user_paused and not self._depth_painting:
            self._preview_playing = True
            self._elapsed.restart()
            self._start_preview_timer()

        self.timeline.set_playing(self._preview_playing if ready else False)
        self.top_bar.preview_button.setEnabled(ready)
        self.top_bar.preview_button.setToolTip(
            "Play or pause the live parallax preview for the selected layer depth map."
            if ready
            else "Preview is disabled because the selected layer has flat depth. Paint gentle depth variation first."
        )
        self.top_bar.preview_button.setText("Pause Preview" if ready and self._preview_playing else "Play Preview")
        if not ready and self._preview_playing:
            self._preview_playing = False
            self._preview_timer.stop()
        self._last_preview_ready = ready

    def _layer_index(self, layer_id: str) -> int | None:
        for index, layer in enumerate(self.layers):
            if layer.id == layer_id:
                return index
        return None

    def _layer_snapshot(self, layer: Layer) -> dict:
        return {
            "source_path": str(layer.source_path),
            "image": layer.image.copy(),
            "name": layer.name,
            "id": layer.id,
            "visible": layer.visible,
            "locked": layer.locked,
            "opacity": layer.opacity,
            "intensity": layer.intensity,
            "motion_scale_x": layer.motion_scale_x,
            "motion_scale_y": layer.motion_scale_y,
            "zoom_strength": layer.zoom_strength,
            "movement_strength": layer.movement_strength,
            "focus_depth": layer.focus_depth,
            "x_offset": layer.x_offset,
            "y_offset": layer.y_offset,
            "scale": layer.scale,
            "depth_map": None if layer.depth_map is None else layer.depth_map.copy(),
            "depth_inverted": layer.depth_inverted,
            "depth_undo_stack": [_copy_step(step) for step in layer.depth_undo_stack],
            "depth_redo_stack": [_copy_step(step) for step in layer.depth_redo_stack],
            # Without these a project-level undo (move, reorder, delete) rebuilt
            # the layer without its figure motion.
            "portrait_rig": None if layer.portrait_rig is None else dict(layer.portrait_rig),
            "portrait_mask": None if layer.portrait_mask is None else layer.portrait_mask.copy(),
            "portrait_hold": None if layer.portrait_hold is None else layer.portrait_hold.copy(),
        }

    def _project_snapshot(self) -> tuple[list[dict], str | None]:
        return ([self._layer_snapshot(layer) for layer in self.layers], self.selected_layer_id)

    def _restore_project_snapshot(self, snapshot: tuple[list[dict], str | None]):
        layers_data, selected_id = snapshot
        restored: list[Layer] = []
        for data in layers_data:
            layer = Layer(
                source_path=Path(data["source_path"]),
                image=data["image"].copy(),
                name=data["name"],
                id=data["id"],
                visible=data["visible"],
                locked=data["locked"],
                opacity=data["opacity"],
                intensity=data["intensity"],
                motion_scale_x=data["motion_scale_x"],
                motion_scale_y=data["motion_scale_y"],
                zoom_strength=data["zoom_strength"],
                movement_strength=data["movement_strength"],
                focus_depth=data["focus_depth"],
                x_offset=data["x_offset"],
                y_offset=data["y_offset"],
                scale=data["scale"],
                depth_map=None if data["depth_map"] is None else data["depth_map"].copy(),
                depth_inverted=data.get("depth_inverted", False),
            )
            layer.depth_undo_stack = [_copy_step(step) for step in data["depth_undo_stack"]]
            layer.depth_redo_stack = [_copy_step(step) for step in data["depth_redo_stack"]]
            rig = data.get("portrait_rig")
            layer.portrait_rig = None if rig is None else dict(rig)
            mask = data.get("portrait_mask")
            layer.portrait_mask = None if mask is None else mask.copy()
            hold = data.get("portrait_hold")
            layer.portrait_hold = None if hold is None else hold.copy()
            restored.append(layer)
        self.layers = restored
        self.selected_layer_id = selected_id if selected_id in {layer.id for layer in restored} else (restored[-1].id if restored else None)
        self._last_paint_point = None
        self._active_transform_before = None
        self._refresh_layers()

    def _record_project_action(self, before: tuple[list[dict], str | None], after: tuple[list[dict], str | None], label: str):
        self._undo_actions.append(("state", before, after, label))
        if len(self._undo_actions) > 50:
            self._undo_actions.pop(0)
        self._redo_actions.clear()

    def _select_layer(self, layer_id: str):
        self.selected_layer_id = layer_id
        self._last_paint_point = None
        layer = self._selected_layer()
        if layer is not None:
            self.controls.set_selected_layer_motion(layer, layer.locked)
        self._refresh_layers()
        if layer:
            self.status_controller.info(f"Selected {layer.name}")

    def _rename_layer(self, layer_id: str):
        layer = next((item for item in self.layers if item.id == layer_id), None)
        if layer is None:
            return
        before = self._project_snapshot()
        name, accepted = QInputDialog.getText(self, "Rename Layer", "Layer name:", text=layer.name)
        clean_name = name.strip()
        if accepted and clean_name:
            layer.name = clean_name
            self.selected_layer_id = layer.id
            self._last_paint_point = None
            self._refresh_layers()
            after = self._project_snapshot()
            self._record_project_action(before, after, "Renamed layer")
            self.status_controller.info(f"Renamed layer to {clean_name}")

    def _duplicate_layer(self, layer_id: str):
        index = self._layer_index(layer_id)
        if index is None:
            return
        before = self._project_snapshot()
        duplicate = self.layers[index].duplicate()
        duplicate.locked = False
        self.layers.insert(index + 1, duplicate)
        self.selected_layer_id = duplicate.id
        self._last_paint_point = None
        self._refresh_layers()
        after = self._project_snapshot()
        self._record_project_action(before, after, "Duplicated layer")
        self.status_controller.info(f"Duplicated {self.layers[index].name}")

    def _remove_layer(self, layer_id: str):
        index = self._layer_index(layer_id)
        if index is None:
            return
        before = self._project_snapshot()
        removed = self.layers.pop(index)
        if self.layers:
            next_index = min(index, len(self.layers) - 1)
            self.selected_layer_id = self.layers[next_index].id
        else:
            self.selected_layer_id = None
        self._last_paint_point = None
        self._refresh_layers()
        after = self._project_snapshot()
        self._record_project_action(before, after, "Removed layer")
        self.status_controller.info(f"Removed {removed.name}")

    def _toggle_layer_visibility(self, layer_id: str):
        layer = next((item for item in self.layers if item.id == layer_id), None)
        if layer is None:
            return
        before = self._project_snapshot()
        layer.visible = not layer.visible
        self.selected_layer_id = layer.id
        self._last_paint_point = None
        self._refresh_layers()
        after = self._project_snapshot()
        self._record_project_action(before, after, "Toggled visibility")
        state = "visible" if layer.visible else "hidden"
        self.status_controller.info(f"{layer.name} is {state}")

    def _toggle_layer_lock(self, layer_id: str):
        layer = next((item for item in self.layers if item.id == layer_id), None)
        if layer is None:
            return
        before = self._project_snapshot()
        layer.locked = not layer.locked
        self.selected_layer_id = layer.id
        self._last_paint_point = None
        self._refresh_layers()
        after = self._project_snapshot()
        self._record_project_action(before, after, "Toggled lock")
        state = "locked" if layer.locked else "unlocked"
        self.status_controller.info(f"{layer.name} transform is {state}")

    def _reorder_layer(self, layer_id: str, target_display_index: int):
        index = self._layer_index(layer_id)
        if index is None:
            return
        display_layers = list(reversed(self.layers))
        try:
            source_display_index = next(i for i, layer in enumerate(display_layers) if layer.id == layer_id)
        except StopIteration:
            return
        target_display_index = max(0, min(len(display_layers), target_display_index))
        if source_display_index == target_display_index or source_display_index + 1 == target_display_index:
            return
        before = self._project_snapshot()
        layer = display_layers.pop(source_display_index)
        if source_display_index < target_display_index:
            target_display_index -= 1
        display_layers.insert(target_display_index, layer)
        self.layers = list(reversed(display_layers))
        self.selected_layer_id = layer_id
        self._last_paint_point = None
        self._refresh_layers()
        after = self._project_snapshot()
        self._record_project_action(before, after, "Reordered layers")

    def _move_layer_up(self, layer_id: str):
        index = self._layer_index(layer_id)
        if index is None:
            return
        display_index = len(self.layers) - 1 - index
        self._reorder_layer(layer_id, max(0, display_index - 1))

    def _move_layer_down(self, layer_id: str):
        index = self._layer_index(layer_id)
        if index is None:
            return
        display_index = len(self.layers) - 1 - index
        self._reorder_layer(layer_id, min(len(self.layers), display_index + 1))

    def _set_brush_settings(self, settings: BrushSettings):
        self.brush_settings = settings
        self._push_brush_preview()

    def _push_brush_preview(self):
        """Send the brush ring to the canvas in the units the canvas draws in.

        BrushSettings.size is in source pixels, because that is what the stroke
        is stamped at, but the canvas measures against the composite, which is a
        downscaled preview for anything larger than PREVIEW_MAX_DIM.
        """
        settings = self.brush_settings
        self.canvas.set_brush_preview(
            max(1, int(round(settings.size * self._preview_scale()))),
            settings.opacity,
            settings.erase,
            settings.hardness,
            settings.depth_value,
        )

    def _set_motion_settings(self, settings: MotionSettings):
        fps_changed = settings.preview_fps != self.motion_settings.preview_fps
        self.motion_settings = settings
        selected = self._selected_layer()
        if selected is not None:
            selected.intensity = settings.layer_intensity
            selected.motion_scale_x = settings.motion_scale_x
            selected.motion_scale_y = settings.motion_scale_y
            selected.zoom_strength = settings.zoom_strength
            selected.movement_strength = settings.movement_strength
            selected.focus_depth = settings.focus_depth
            selected.global_intensity = settings.global_intensity
            selected.duration = settings.duration
            selected.loop_type = settings.loop_type
        # Restarting the timer on every slider step kept postponing the tick it
        # was meant to drive, so only touch it when the rate itself changed.
        if fps_changed:
            self._start_preview_timer()
        self._request_preview_refresh()

    def _cached_amplitude(self, layer: Layer, width: int, height: int) -> float:
        """motion_amplitude, remembered until the depth map changes.

        The amplitude is normalised by the depth map's standard deviation, and
        computing that over a 12MP map costs 25ms. It was being recomputed on
        every preview frame to produce a single number that only moves when the
        depth does, which put the floor on a preview frame at 41ms: a hard
        ceiling of 24fps, and the reason picking 30 or 60 changed nothing at all.
        """
        key = (layer.id, layer.depth_revision, width, height)
        if self._amplitude_key != key:
            self._amplitude_key = key
            self._amplitude_value = motion_amplitude(width, height, ensure_depth_map(layer))
        return self._amplitude_value

    def _start_preview_timer(self):
        interval = max(1, int(1000 / max(1, self.motion_settings.preview_fps)))
        self._preview_timer.start(interval)

    def _set_preview_fps(self, fps: int):
        """Set the preview playback rate, and with it the export default.

        Frame rate is smoothness only — loop speed comes from duration in both
        the preview and the exporter — so this changes how the motion reads,
        not how fast it runs.
        """
        self.motion_settings = _dc.replace(self.motion_settings, preview_fps=int(fps))
        # The panel rebuilds MotionSettings from its own widgets on every slider
        # move, so it has to carry the new rate or the next edit reverts it.
        self.controls.set_preview_fps(int(fps))
        self._frame_times.clear()
        self._report_measured_fps(None)
        self._start_preview_timer()

    def _record_frame_time(self):
        """Track the rate the preview is really managing, over a ~1s window."""
        now = time.monotonic()
        self._frame_times.append(now)
        while len(self._frame_times) > 2 and now - self._frame_times[0] > 1.0:
            self._frame_times.popleft()
        if len(self._frame_times) < 5:
            return
        span = self._frame_times[-1] - self._frame_times[0]
        if span <= 0:
            return
        self._report_measured_fps((len(self._frame_times) - 1) / span)

    def _apply_body_relief_motion(self, layer: Layer, motion: dict):
        """Set the motion controls to suit the depth Body Relief just wrote.

        Generating a per-part depth map and leaving the sliders where they were
        wastes it, and fixed values would be wrong for most pictures. Every
        number here is derived from the scene by `body_model._suggest_motion`.
        The panel is updated too, so the new positions are visible and can be
        taken over by hand from there.
        """
        self.motion_settings = _dc.replace(self.motion_settings, **motion)
        layer.focus_depth = motion["focus_depth"]
        layer.motion_scale_x = motion["motion_scale_x"]
        layer.motion_scale_y = motion["motion_scale_y"]
        layer.zoom_strength = motion["zoom_strength"]
        layer.intensity = motion["layer_intensity"]
        layer.duration = motion["duration"]
        self.controls.set_motion_settings(self.motion_settings)
        self._request_preview_refresh()

    def _report_measured_fps(self, measured: float | None):
        """Say so when the preview cannot keep up with the selected rate.

        Goes to the status bar rather than a label, since the widget that used
        to carry it is not on screen.
        """
        selector = self.top_bar.fps_selector
        target = selector.value()
        if measured is None or measured >= target * 0.85:
            selector.setEnabled(True)
            return
        self.status_controller.info(
            f"Preview is managing {measured:.0f} fps of {target}. The export still "
            "renders every frame."
        )

    def _preview_motion(self) -> MotionSettings:
        """The motion the preview is actually rendering.

        `_render_preview_frame` reads the selected layer, but selecting a layer
        refreshes the panel with emit=False, so `self.motion_settings` goes
        stale. Exporting from it rendered a different animation from the one on
        screen.
        """
        sel = self._selected_layer() or (self.layers[0] if self.layers else None)
        if sel is None:
            return self.motion_settings
        return _dc.replace(
            self.motion_settings,
            duration=sel.duration,
            loop_type=sel.loop_type,
            global_intensity=sel.global_intensity,
            focus_depth=sel.focus_depth,
        )

    def _request_depth_overlay_refresh(self):
        """Repaint just the depth overlay, at most once per frame.

        Brushing fires many move events per second. Rebuilding the overlay
        synchronously on each one is what made painting crawl.
        """
        self._overlay_dirty = True
        if not self._overlay_refresh_timer.isActive():
            self._overlay_refresh_timer.start(16)

    def _redraw_depth_overlay(self):
        layer = self._selected_layer()
        composite = self.canvas.stage.composite_image
        if composite is None or layer is None:
            return
        self.canvas.set_depth_overlay(self._depth_overlay_for_selected(composite, layer))
        self._overlay_dirty = False

    def _request_preview_refresh(self):
        """Ask for one repaint soon, collapsing bursts of setting changes.

        While the preview is playing its own timer already repaints at the
        preview frame rate, so no extra work is scheduled at all.
        """
        if self._preview_playing:
            return
        if not self._preview_refresh_timer.isActive():
            self._preview_refresh_timer.start(16)

    def _tick_preview(self):
        if not self._preview_playing:
            return
        self._render_preview_frame()

    def _render_preview_frame(self):
        if not self.layers:
            return
        sel = self._selected_layer() or self.layers[0]
        elapsed = self._elapsed.elapsed() / 1000 if self._preview_playing else self._paused_elapsed
        phase = loop_phase(
            elapsed,
            sel.duration,
            1.0,
            sel.loop_type,
        )
        visible_layers = [l for l in self.layers if l.visible and not l.image.isNull()]
        orig_w = max((l.image.width() for l in visible_layers), default=800)
        orig_h = max((l.image.height() for l in visible_layers), default=600)
        # Amplitude is a distance in pixels, so it has to be expressed in the
        # pixels being rendered. The preview renders downscaled proxies; feeding
        # them the source-resolution amplitude moved the preview by 0.47 of the
        # frame width where the export moved by 0.15, which is the preview and
        # the export disagreeing about how strong the motion is.
        amplitude = self._cached_amplitude(sel, orig_w, orig_h) * self._preview_scale()

        frame = composite_animated_layers(
            self._preview_layers(),
            phase,
            amplitude,
            global_intensity=sel.global_intensity,
            depth_focus=sel.focus_depth,
            loop_type=sel.loop_type,
        )
        selected_layer = self._selected_layer()
        self.canvas.set_composite(frame, selected_layer.name if selected_layer else "")
        # The depth overlay does not change between animation frames, and
        # rebuilding it costs ~7ms at full resolution. Doing that every tick was
        # most of the lag once Auto Depth gave the preview something to play.
        if self._overlay_dirty:
            self.canvas.set_depth_overlay(self._depth_overlay_for_selected(frame, selected_layer))
            self._overlay_dirty = False
        self.timeline.set_time(elapsed % max(0.001, sel.duration), sel.duration)
        if self._preview_playing:
            self._record_frame_time()

    # Preview never needs more pixels than the canvas can show. A 12MP photo
    # displaced at full resolution costs ~20x more than it can display.
    PREVIEW_MAX_DIM = 1280

    def _preview_scale(self) -> float:
        visible = [l for l in self.layers if l.visible and not l.image.isNull()]
        if not visible:
            return 1.0
        longest = max(max(l.image.width(), l.image.height()) for l in visible)
        if longest <= self.PREVIEW_MAX_DIM:
            return 1.0
        return self.PREVIEW_MAX_DIM / float(longest)

    def _preview_layers(self) -> list[Layer]:
        """Downscaled stand-ins for the layers, sharing their live settings.

        Only the two expensive pieces are cached: the scaled pixels and the
        scaled depth map. The proxy Layer itself is rebuilt on every call so it
        always carries the current motion settings. Caching the whole proxy is
        what made the motion controls look dead on any photo large enough to be
        downscaled: the sliders wrote to the real layer while the preview kept
        rendering a snapshot taken when the proxy was first built.
        """
        scale = self._preview_scale()
        if scale >= 1.0:
            return self.layers
        cache: dict = {}
        proxies = []
        for layer in self.layers:
            depth = ensure_depth_map(layer)
            w = max(1, int(layer.image.width() * scale))
            h = max(1, int(layer.image.height() * scale))

            # Pixels and depth are cached under separate keys. Scaling 12MP of
            # artwork is the expensive half and the artwork does not change
            # while painting, so a stroke only pays to rescale the depth map.
            image_key = ("img", layer.id, layer.image.cacheKey(), scale)
            small = self._proxy_cache.get(image_key)
            if small is None:
                small = layer.image.scaled(
                    w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            cache[image_key] = small

            # depth_revision covers brush strokes, which write into the existing
            # array and so cannot be spotted by comparing identity.
            depth_key = ("depth", layer.id, scale, layer.depth_revision)
            small_depth = self._proxy_cache.get(depth_key)
            if small_depth is None:
                small_depth = cv2.resize(depth, (w, h), interpolation=cv2.INTER_AREA)
            cache[depth_key] = small_depth

            proxies.append(_dc.replace(layer, image=small, depth_map=small_depth))
        self._proxy_cache = cache
        return proxies

    def _composite_layer_offset(self, composite: QImage | None, layer: Layer) -> tuple[int, int] | None:
        if composite is None:
            return None
        # The composite may be a downscaled preview, so measure the layer in the
        # same space rather than in source pixels.
        preview = self._preview_scale()
        scaled_w = int(layer.image.width() * layer.scale * preview)
        scaled_h = int(layer.image.height() * layer.scale * preview)
        return (
            (composite.width() - scaled_w) // 2 + layer.x_offset,
            (composite.height() - scaled_h) // 2 + layer.y_offset,
        )

    def _depth_overlay_for_selected(self, composite: QImage | None, layer: Layer | None) -> QImage | None:
        if composite is None or layer is None or not layer.visible:
            return None
        depth = ensure_depth_map(layer)
        if layer.portrait_rig:
            # A figure motion does not move by depth, so show what moves
            # instead: red moves, blue is held still (the background, and
            # anything brushed with Erase).
            moving = (
                layer.portrait_mask.astype(np.float32)
                if layer.portrait_mask is not None
                else np.ones_like(depth)
            )
            if layer.portrait_hold is not None:
                moving = moving * (1.0 - np.clip(layer.portrait_hold, 0.0, 1.0))
            depth = 0.15 + 0.7 * moving
        # The overlay is drawn into the composite, which is a downscaled preview
        # for anything past PREVIEW_MAX_DIM, so the depth map has to be measured
        # in the same space. Drawing it at source resolution pinned the top left
        # corner of the map over the picture at 1:1 and cropped away the rest,
        # which meant a stroke anywhere but the top left left the overlay looking
        # completely unchanged. Resizing the float map before colouring it is
        # also several times cheaper than scaling the coloured image, and this
        # runs on every overlay refresh while a stroke is in progress.
        scale = layer.scale * self._preview_scale()
        if abs(scale - 1.0) > 1e-3:
            target_w = max(1, int(depth.shape[1] * scale))
            target_h = max(1, int(depth.shape[0] * scale))
            depth = cv2.resize(depth, (target_w, target_h), interpolation=cv2.INTER_AREA)
        depth_image = depth_to_qimage(depth)
        if depth_image is None:
            return None
        offset = self._composite_layer_offset(composite, layer)
        if offset is None:
            return None
        overlay = QImage(composite.width(), composite.height(), QImage.Format.Format_ARGB32_Premultiplied)
        overlay.fill(QColor(0, 0, 0, 0))
        painter = QPainter(overlay)
        painter.drawImage(offset[0], offset[1], depth_image)
        painter.end()
        return overlay

    def _paint_selected_depth(self, composite_x: int, composite_y: int, begin_stroke: bool):
        layer = self._selected_layer()
        if layer is None or not layer.visible:
            return
        # Reuse the already-displayed composite image for offset — avoids a full recomposite per stroke
        composite = self.canvas.stage.composite_image
        if composite is None:
            return
        offset = self._composite_layer_offset(composite, layer)
        if offset is None:
            return
        layer_x = composite_x - offset[0]
        layer_y = composite_y - offset[1]
        if layer.scale != 1.0:
            layer_x = int(layer_x / layer.scale)
            layer_y = int(layer_y / layer.scale)
        # The canvas reports positions in the (possibly downscaled) preview
        # composite, but depth is painted into the full-resolution map.
        preview_scale = self._preview_scale()
        if preview_scale < 1.0:
            layer_x = int(layer_x / preview_scale)
            layer_y = int(layer_y / preview_scale)
        if layer_x < 0 or layer_y < 0 or layer_x >= layer.image.width() or layer_y >= layer.image.height():
            return
        if begin_stroke:
            self._depth_painting = True
            if self._preview_playing:
                self._preview_paused_for_paint = True
                self._preview_timer.stop()
            push_depth_undo(layer)
            self._record_depth_action(layer)
            self._last_paint_point = None

        points = [(layer_x, layer_y)]
        if self._last_paint_point is not None:
            last_x, last_y = self._last_paint_point
            dx = layer_x - last_x
            dy = layer_y - last_y
            # Euclidean distance so diagonal strokes get correct stamp density
            dist = (dx * dx + dy * dy) ** 0.5
            step = max(2, int(self.brush_settings.size * 0.18))
            count = max(1, int(dist / step))
            points = [
                (
                    int(last_x + dx * i / count),
                    int(last_y + dy * i / count),
                )
                for i in range(1, count + 1)
            ]

        for x, y in points:
            erase_mode = self.brush_settings.erase
            if layer.portrait_rig:
                # The figure motions do not move by depth, so the brush edits
                # what moves instead: Erase holds an area still, Paint frees it.
                paint_hold(
                    layer,
                    x,
                    y,
                    self.brush_settings.size,
                    erase_mode,
                    self.brush_settings.hardness,
                    max(0.55, self.brush_settings.opacity) if erase_mode else self.brush_settings.opacity,
                )
                continue
            paint_depth(
                layer,
                x,
                y,
                self.brush_settings.size,
                0.5 if erase_mode else self.brush_settings.depth_value,
                self.brush_settings.hardness,
                max(0.55, self.brush_settings.opacity) if erase_mode else self.brush_settings.opacity,
            )
        self._last_paint_point = (layer_x, layer_y)
        # Painting depth does not change the composited artwork, so a full
        # _refresh_layers (recomposite every layer at full resolution, rebuild
        # the control panel, re-check preview readiness) per mouse-move event
        # was the reason brushing crawled. Only the depth overlay changes.
        self._request_depth_overlay_refresh()

    def _finish_depth_paint(self):
        self._last_paint_point = None
        was_painting = self._depth_painting
        self._depth_painting = False
        # Once, at the end of the stroke rather than per stamp: a brush edge the
        # displacement cannot stretch gets feathered until it can. Without this,
        # raising Hardness or Depth Value one notch above the defaults tears the
        # edge of the area that was just painted.
        layer = self._selected_layer()
        if was_painting and layer is not None and not layer.portrait_rig and relax_paint_folds(layer):
            self._request_depth_overlay_refresh()
        if self._preview_paused_for_paint and self._motion_preview_ready():
            self._preview_paused_for_paint = False
            self._elapsed.restart()
            self._start_preview_timer()
            self._tick_preview()
            return
        if self._motion_preview_ready() and not self._preview_user_paused:
            self._preview_playing = True
            self._preview_paused_for_paint = False
            self._elapsed.restart()
            self._start_preview_timer()
            self._tick_preview()
            self._sync_preview_readiness()
            return
        self._preview_paused_for_paint = False

    def _move_selected_layer(self, dx: int, dy: int):
        layer = self._selected_layer()
        if layer is None or not layer.visible or layer.locked:
            return
        layer.x_offset += dx
        layer.y_offset += dy
        self._refresh_layers(refresh_panel=False)

    def _resize_selected_layer(self, scale: float):
        layer = self._selected_layer()
        if layer is None or not layer.visible or layer.locked:
            return
        layer.scale = max(0.1, min(4.0, scale))
        self._refresh_layers(refresh_panel=False)

    def _transform_state(self, layer: Layer) -> tuple[str, int, int, float]:
        return (layer.id, layer.x_offset, layer.y_offset, layer.scale)

    def _begin_transform_edit(self):
        layer = self._selected_layer()
        if layer is None or not layer.visible or layer.locked:
            self._active_transform_before = None
            return
        self._active_transform_before = self._transform_state(layer)

    def _finish_transform_edit(self):
        before = self._active_transform_before
        self._active_transform_before = None
        if before is None:
            return
        layer = next((item for item in self.layers if item.id == before[0]), None)
        if layer is None:
            return
        after = self._transform_state(layer)
        if before == after:
            return
        self._undo_actions.append(("transform", before, after))
        if len(self._undo_actions) > 50:
            self._undo_actions.pop(0)
        self._redo_actions.clear()

    def _restore_transform_state(self, state: tuple[str, int, int, float]) -> Layer | None:
        layer = next((item for item in self.layers if item.id == state[0]), None)
        if layer is None:
            return None
        layer.x_offset = state[1]
        layer.y_offset = state[2]
        layer.scale = state[3]
        self.selected_layer_id = layer.id
        return layer

    def _record_depth_action(self, layer: Layer):
        self._undo_actions.append(("depth", layer.id))
        if len(self._undo_actions) > 50:
            self._undo_actions.pop(0)
        self._redo_actions.clear()

    def _clear_selected_depth(self):
        layer = self._selected_layer()
        if layer is None:
            self.status_controller.warning("Select a layer before editing depth")
            return
        clear_depth(layer)
        layer.portrait_rig = None
        layer.portrait_mask = None
        self._record_depth_action(layer)
        self._refresh_layers(refresh_panel=False)
        self.controls.set_figure_mode(False)
        self.status_controller.info(f"Cleared depth for {layer.name}")

    def _invert_selected_depth(self):
        layer = self._selected_layer()
        if layer is None:
            self.status_controller.warning("Select a layer before editing depth")
            return
        invert_depth(layer)
        self._record_depth_action(layer)
        self._refresh_layers(refresh_panel=False)
        self.status_controller.info(f"Inverted depth for {layer.name}")

    def _blur_selected_depth(self):
        layer = self._selected_layer()
        if layer is None:
            self.status_controller.warning("Select a layer before editing depth")
            return
        blur_depth(layer)
        self._record_depth_action(layer)
        self._refresh_layers(refresh_panel=False)
        self.status_controller.info(f"Softened depth once for {layer.name}")

    def _undo_selected_depth(self):
        if self._undo_actions:
            action = self._undo_actions.pop()
            if action[0] == "state":
                self._restore_project_snapshot(action[1])
                self._redo_actions.append(action)
                self.status_controller.info(f"Undid {action[3].lower()}")
                return
            if action[0] == "transform":
                self._restore_transform_state(action[1])
                self._last_paint_point = None
                self._redo_actions.append(action)
                self._refresh_layers(refresh_panel=False)
                self.status_controller.info("Undid layer transform")
                return
            if action[0] == "depth":
                layer = next((item for item in self.layers if item.id == action[1]), None)
                if layer is not None and undo_depth(layer):
                    self.selected_layer_id = layer.id
                    self._last_paint_point = None
                    self._redo_actions.append(action)
                    self._refresh_layers(refresh_panel=False)
                    self.status_controller.info("Undid depth edit")
                return
        layer = self._selected_layer()
        if layer is not None and undo_depth(layer):
            self._last_paint_point = None
            self._refresh_layers(refresh_panel=False)
            self.status_controller.info("Undid depth edit")

    def _redo_selected_depth(self):
        if self._redo_actions:
            action = self._redo_actions.pop()
            if action[0] == "state":
                self._restore_project_snapshot(action[2])
                self._undo_actions.append(action)
                self.status_controller.info(f"Redid {action[3].lower()}")
                return
            if action[0] == "transform":
                self._restore_transform_state(action[2])
                self._last_paint_point = None
                self._undo_actions.append(action)
                self._refresh_layers(refresh_panel=False)
                self.status_controller.info("Redid layer transform")
                return
            if action[0] == "depth":
                layer = next((item for item in self.layers if item.id == action[1]), None)
                if layer is not None and redo_depth(layer):
                    self.selected_layer_id = layer.id
                    self._last_paint_point = None
                    self._undo_actions.append(action)
                    self._refresh_layers(refresh_panel=False)
                    self.status_controller.info("Redid depth edit")
                return
        layer = self._selected_layer()
        if layer is not None and redo_depth(layer):
            self._last_paint_point = None
            self._refresh_layers(refresh_panel=False)
            self.status_controller.info("Redid depth edit")

    def _auto_depth_selected(self, relief: bool = False):
        layer = self._selected_layer()
        if layer is None:
            self.status_controller.warning("Select a layer before generating depth")
            return

        model_id = self.settings.depth_model
        model = depth_model.get_model(model_id)
        use_model = bool(model.filename) and depth_model.is_available()

        if use_model:
            # Downloads on first use, then runs inference; both report progress.
            dialog = DepthModelDialog(
                layer.image, model_id, self, relief=relief,
                relief_strength=self.settings.body_relief_strength if relief else None,
                pose_id=self.settings.pose_model if relief else None,
                relief_weights=(
                    body_model.ReliefWeights.from_settings(self.settings)
                    if relief else None
                ),
            )
            dialog.set_image(layer.image)
            dialog.start()
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.depth_map is None:
                # Cancelled, or it could not run. The dialog already said why;
                # say it again here so a run that did nothing is not mistaken
                # for one that produced the same result as Auto Depth.
                if relief:
                    self.status_controller.warning(
                        "Body Relief did not run, so the depth map is unchanged"
                    )
                return
            push_depth_undo(layer)
            layer.depth_map = dialog.depth_map
            layer.depth_inverted = False
            layer.portrait_rig = None
            layer.portrait_mask = None
            layer.portrait_hold = None
            touch_depth(layer)
            if relief:
                from app.core.body_model import body_part_depth

                detail = getattr(body_part_depth, "last_report", "")
                source = f"body relief ({detail})" if detail else "body relief"
                motion = getattr(body_part_depth, "suggested_motion", None)
                if motion:
                    self._apply_body_relief_motion(layer, motion)
            else:
                source = model.label
        elif relief:
            # Body relief needs a model that can find the subject; the
            # brightness heuristic has no idea where one is.
            self.status_controller.warning(
                "Body Relief needs a depth model. Pick one in Settings."
            )
            return
        else:
            auto_depth(layer)
            layer.portrait_rig = None
            layer.portrait_mask = None
            layer.portrait_hold = None
            source = "built-in heuristic"

        self._record_depth_action(layer)
        self._refresh_layers(refresh_panel=False)
        self.controls.set_figure_mode(False)
        self.status_controller.info(f"Depth generated for {layer.name} using {source}")

    def _portrait_selected(self, style: str = "idle"):
        """Depth, figure mask and head rig for the portrait motion (app/core/portrait.py)."""
        from app.core import portrait
        from app.core.portrait import PORTRAIT_POSE

        name, duration = {
            portrait.FLAUNT: ("Flaunt", portrait.FLAUNT_DURATION),
            portrait.BOUNCE: ("Bounce", portrait.BOUNCE_DURATION),
        }.get(style, ("Portrait", portrait.PORTRAIT_DURATION))

        layer = self._selected_layer()
        if layer is None:
            self.status_controller.warning("Select a layer before generating depth")
            return
        model_id = self.settings.depth_model
        if not depth_model.get_model(model_id).filename or not depth_model.is_available():
            self.status_controller.warning(f"{name} needs a depth model. Pick one in Settings.")
            return

        dialog = DepthModelDialog(
            layer.image, model_id, self, portrait=True, pose_id=PORTRAIT_POSE,
        )
        dialog.set_image(layer.image)
        dialog.start()
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.depth_map is None:
            self.status_controller.warning(f"{name} did not run, so the layer is unchanged")
            return
        if dialog.rig is None:
            self.status_controller.warning(
                f"{name} found no face in this layer, so the layer is unchanged"
            )
            return

        push_depth_undo(layer)
        layer.depth_map = dialog.depth_map
        layer.depth_inverted = False
        layer.portrait_rig = dict(dialog.rig, style=style)
        layer.portrait_mask = dialog.mask
        layer.portrait_hold = None
        touch_depth(layer)
        # Intensity sits at the design strength, mid-slider, so it can be
        # turned up as well as down. Idle wants the
        # longest loop, the closest this app gets to the reference's 14-second
        # orbit; flaunt wants two swings and bounce two ovals.
        layer.intensity = portrait.REFERENCE_INTENSITY
        layer.movement_strength = 1.0
        layer.motion_scale_x = 1.0
        layer.motion_scale_y = 1.0
        layer.duration = duration
        self.motion_settings = _dc.replace(
            self.motion_settings,
            layer_intensity=portrait.REFERENCE_INTENSITY,
            movement_strength=1.0,
            motion_scale_x=1.0,
            motion_scale_y=1.0,
            duration=duration,
        )
        self.controls.set_motion_settings(self.motion_settings)
        self._record_depth_action(layer)
        self._refresh_layers(refresh_panel=False)
        self._request_preview_refresh()
        self.controls.set_figure_mode(True)
        self._request_depth_overlay_refresh()
        self.status_controller.info(f"{name} motion on {layer.name}")

    def closeEvent(self, event):
        size = self.size()
        self.settings.window_width = size.width()
        self.settings.window_height = size.height()
        save_settings(self.settings)
        super().closeEvent(event)
