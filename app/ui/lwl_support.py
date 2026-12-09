"""The "buy me a coffee" support section and its occasional reminder.

Long Weekend Labs apps are free, so they ask for support at most a few times a
year and never with a popup. After two weeks of days on which the app actually
ran, a small heart button appears in the status bar for one week. Clicking it
opens the About dialog, which has the Support section. Ignoring it is fine: the
heart goes away by itself and does not come back for three months.

"I already did" and "Don't remind me" end the reminder on this computer for
good. There are no accounts and nothing is sent anywhere, so the app cannot
know who donated; it takes the user's word for it.

This file is shared, unchanged, by several Long Weekend Labs apps. It works
with PyQt6 and PySide6, whichever the app has already imported. Call
configure() once at startup.
"""
from __future__ import annotations

import datetime as _dt
import sys

if "PySide6" in sys.modules or "PyQt6" not in sys.modules:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:  # pragma: no cover - PyQt6 app
        from PyQt6 import QtCore, QtGui, QtWidgets
else:
    from PyQt6 import QtCore, QtGui, QtWidgets

SPONSOR_URL = "https://github.com/sponsors/longweekendlabs"

DAYS_BEFORE_FIRST_ASK = 14   # days on which the app ran, not calendar days
SHOW_FOR_DAYS = 7            # how long the heart stays in the status bar
DAYS_BETWEEN_ASKS = 90       # quiet period after each ask
DAYS_AFTER_COFFEE = 365      # quiet period after someone clicks through

_APP_NAME = "this app"
_ACCENT = "#e6a700"
_SETTINGS: QtCore.QSettings | None = None
_OPEN_URL = None


def configure(app_name: str, accent: str, settings: QtCore.QSettings | None = None, open_url=None) -> None:
    """Set the app's name, its accent colour, where the reminder state is kept
    (by default QSettings "Long Weekend Labs"/app name, group "support"), and
    optionally the app's own way of opening a web page."""
    global _APP_NAME, _ACCENT, _SETTINGS, _OPEN_URL
    _APP_NAME, _ACCENT, _OPEN_URL = app_name, accent, open_url
    _SETTINGS = settings or QtCore.QSettings("Long Weekend Labs", app_name)


def _settings() -> QtCore.QSettings:
    global _SETTINGS
    if _SETTINGS is None:
        _SETTINGS = QtCore.QSettings("Long Weekend Labs", _APP_NAME)
    return _SETTINGS


def _get(key: str, default=""):
    value = _settings().value(f"support/{key}", default)
    return default if value is None else value


def _set(key: str, value) -> None:
    _settings().setValue(f"support/{key}", value)
    _settings().sync()


def _days_used() -> int:
    try:
        return int(_get("days_used", 0))
    except (TypeError, ValueError):
        return 0


def _today() -> _dt.date:
    return _dt.date.today()


def _parse(value) -> _dt.date | None:
    try:
        return _dt.date.fromisoformat(str(value))
    except ValueError:
        return None


# Reminder logic -------------------------------------------------------------

def answered() -> bool:
    """True once the user said they supported, or asked not to be asked."""
    return _get("state") in ("supported", "never")


def record_use(today: _dt.date | None = None) -> None:
    """Count one more day of use and open a reminder window when one is due.
    Cheap and idempotent: call it at startup and then every hour."""
    today = today or _today()
    if answered():
        return
    if _get("last_day") != today.isoformat():
        _set("last_day", today.isoformat())
        _set("days_used", _days_used() + 1)
    if _days_used() < DAYS_BEFORE_FIRST_ASK:
        return
    next_ask = _parse(_get("next_ask"))
    if next_ask is None or today >= next_ask:
        # Open a one-week window and schedule the next one now, so ignoring
        # the heart never leads to it being shown again sooner.
        _set("visible_until", (today + _dt.timedelta(days=SHOW_FOR_DAYS - 1)).isoformat())
        _set("next_ask", (today + _dt.timedelta(days=DAYS_BETWEEN_ASKS)).isoformat())


def reminder_visible(today: _dt.date | None = None) -> bool:
    if answered():
        return False
    until = _parse(_get("visible_until"))
    return until is not None and (today or _today()) <= until


def opened_sponsor_page(today: _dt.date | None = None) -> None:
    """The user clicked through to the sponsor page: thank them by staying
    quiet for a year (they can still say "I already did" for good)."""
    today = today or _today()
    _set("visible_until", "")
    _set("next_ask", (today + _dt.timedelta(days=DAYS_AFTER_COFFEE)).isoformat())


def mark_supported() -> None:
    _set("visible_until", "")
    _set("state", "supported")


def stop_asking() -> None:
    _set("visible_until", "")
    _set("state", "never")


def reset() -> None:
    """Turn the occasional reminder back on."""
    _set("state", "")


def open_sponsor_page() -> None:
    opened_sponsor_page()
    if _OPEN_URL is not None:
        _OPEN_URL(SPONSOR_URL)
    else:
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(SPONSOR_URL))


# Widgets --------------------------------------------------------------------

def _heart_icon(color: str, size: int = 16) -> QtGui.QIcon:
    pm = QtGui.QPixmap(size * 2, size * 2)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    s = size * 2
    path = QtGui.QPainterPath()
    path.moveTo(s * 0.5, s * 0.86)
    path.cubicTo(s * 0.12, s * 0.6, s * 0.04, s * 0.36, s * 0.2, s * 0.2)
    path.cubicTo(s * 0.34, s * 0.06, s * 0.48, s * 0.14, s * 0.5, s * 0.28)
    path.cubicTo(s * 0.52, s * 0.14, s * 0.66, s * 0.06, s * 0.8, s * 0.2)
    path.cubicTo(s * 0.96, s * 0.36, s * 0.88, s * 0.6, s * 0.5, s * 0.86)
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(color))
    p.drawPath(path)
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QtGui.QIcon(pm)


class SupportBox(QtWidgets.QFrame):
    """The Support section of an About dialog. reminders=False leaves out the
    "I already did / Don't remind me" row, for apps without the heart."""

    def __init__(self, parent=None, reminders: bool = True):
        super().__init__(parent)
        self._reminders = reminders
        self.setObjectName("lwlSupportBox")
        accent = QtGui.QColor(_ACCENT)
        self.setStyleSheet(
            f"QFrame#lwlSupportBox {{ background: rgba({accent.red()}, {accent.green()}, {accent.blue()}, 18);"
            f" border: 1px solid rgba({accent.red()}, {accent.green()}, {accent.blue()}, 70); border-radius: 10px; }}"
            "QFrame#lwlSupportBox QLabel { background: transparent; border: none; }")
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(14)
        heart = QtWidgets.QLabel()
        heart.setPixmap(_heart_icon("#db61a2", 22).pixmap(22, 22))
        row.addWidget(heart, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        col = QtWidgets.QVBoxLayout()
        col.setSpacing(8)
        title = QtWidgets.QLabel("Free, and it stays free.")
        title.setStyleSheet("font-weight: 700; font-size: 13px;")
        col.addWidget(title)
        self._message = QtWidgets.QLabel()
        self._message.setWordWrap(True)
        # Size the wrapped text by its minimum height (see _fit_message): the
        # layouts of fixed-width dialogs ignore height-for-width and clip it.
        policy = self._message.sizePolicy()
        policy.setHeightForWidth(False)
        self._message.setSizePolicy(policy)
        self._message.setStyleSheet("font-size: 12px;")
        col.addWidget(self._message)
        actions = QtWidgets.QHBoxLayout()
        actions.setSpacing(12)
        coffee = QtWidgets.QPushButton("Buy me a coffee")
        coffee.setObjectName("lwlCoffee")
        coffee.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        ink = "#111111" if accent.lightness() > 140 else "#ffffff"
        coffee.setStyleSheet(
            f"QPushButton#lwlCoffee {{ padding: 7px 16px; border-radius: 8px; font-size: 12px; font-weight: 700;"
            f" background: {_ACCENT}; color: {ink}; border: none; }}"
            f"QPushButton#lwlCoffee:hover {{ background: {accent.lighter(112).name()}; }}")
        coffee.setMinimumHeight(30)
        coffee.setToolTip(SPONSOR_URL.split("://", 1)[-1])
        coffee.clicked.connect(self._open)
        actions.addWidget(coffee)
        actions.addStretch()
        col.addLayout(actions)
        quiet = QtWidgets.QHBoxLayout()
        quiet.setSpacing(14)
        self._done = self._text_button("I already did", mark_supported)
        self._never = self._text_button("Don't remind me", stop_asking)
        self._again = self._text_button("Remind me now and then", reset)
        # A child timer, so a pending resize dies with the dialog instead of
        # firing after it is closed.
        self._fit_timer = QtCore.QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._fit_window)
        for button in (self._done, self._never, self._again):
            quiet.addWidget(button)
        quiet.addStretch()
        col.addLayout(quiet)
        row.addLayout(col, 1)
        self._sync()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_message()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_message()

    def _fit_message(self) -> None:
        # A word-wrapped label does not tell a fixed-width dialog how tall it
        # needs to be; reserve that height so nothing is clipped.
        needed = self._message.heightForWidth(max(self._message.width(), 200))
        if needed > 0 and needed != self._message.minimumHeight():
            self._message.setMinimumHeight(needed)
        if hasattr(self, "_fit_timer"):
            self._fit_timer.start()

    def _fit_window(self) -> None:
        # Qt sizes a top-level window by its layout's minimum size and ignores
        # height-for-width, so a fixed-width About dialog with wrapped text comes
        # out too short and its contents overlap. Give it the height it needs.
        window = self.window()
        layout = window.layout() if isinstance(window, QtWidgets.QDialog) else None
        if layout is None or not layout.hasHeightForWidth():
            return
        needed = layout.totalHeightForWidth(window.width())
        if needed > window.height():
            window.setMinimumHeight(needed)
            window.resize(window.width(), needed)

    def _text_button(self, text: str, action) -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.setObjectName("lwlQuiet")
        button.setFlat(True)
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(
            "QPushButton#lwlQuiet { padding: 0; border: none; background: transparent; font-size: 11px; }"
            "QPushButton#lwlQuiet:hover { text-decoration: underline; }")
        button.clicked.connect(lambda: (action(), self._sync()))
        return button

    def _open(self) -> None:
        open_sponsor_page()
        self._sync()

    def _sync(self) -> None:
        state = _get("state") if self._reminders else ""
        if state == "supported":
            text = f"Thank you. That coffee really does keep {_APP_NAME} going."
        elif state == "never":
            text = f"No more reminders. If {_APP_NAME} ever earns a coffee, the button is right here."
        else:
            text = (f"{_APP_NAME} has no price, no ads and no account. If it saved you an evening, "
                    "you can buy me a coffee through GitHub Sponsors. Nothing gets locked behind it.")
        self._message.setText(text)
        self._fit_message()
        done = answered()
        self._done.setVisible(self._reminders and not done)
        self._never.setVisible(self._reminders and not done)
        self._again.setVisible(self._reminders and done)


class SupportHeart(QtWidgets.QToolButton):
    """The occasional heart for a status bar. It shows itself only during a
    reminder week and calls open_about when clicked."""

    def __init__(self, open_about, parent=None):
        super().__init__(parent)
        self._open_about = open_about
        self.setObjectName("lwlSupportHeart")
        self.setIcon(_heart_icon("#db61a2"))
        self.setText("Support")
        self.setToolTip(f"Enjoying {_APP_NAME}? It is free. Support it if you like.")
        self.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setAutoRaise(True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QToolButton#lwlSupportHeart { padding: 1px 6px; font-size: 11px; }")
        self.clicked.connect(self._clicked)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(60 * 60 * 1000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def refresh(self) -> None:
        record_use()
        self.setVisible(reminder_visible())

    def _clicked(self) -> None:
        self._open_about()
        self.setVisible(reminder_visible())
