"""Show a view in its own window and dock it back (e.g. Decoded Blocks on a second monitor).

The view widget itself moves between the tab and the window, so it keeps its state and
live updates; the tab shows a placeholder while the view is out.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .widgets import make_button, muted_label


class PopoutWindow(QWidget):
    closed = Signal()

    def __init__(self, title: str, parent: QWidget) -> None:
        # Parented to the main window (closes with it), but shown as a separate top-level window.
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(title)
        self.setObjectName("Body")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        self.closed.emit()
        super().closeEvent(event)


class Detachable(QWidget):
    """Tab page that holds ``view`` and can pop it out into a window."""

    def __init__(self, view: QWidget, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._view = view
        self._title = title
        self._window: PopoutWindow | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(view)

        self._placeholder = QWidget()
        inner = QVBoxLayout(self._placeholder)
        inner.addStretch(1)
        heading = QLabel(f"{title} is open in its own window")
        heading.setObjectName("EmptyTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inner.addWidget(heading)
        note = muted_label("It keeps updating there. Close that window or click Dock to bring it back.")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inner.addWidget(note)
        dock = make_button("⇲  Dock here", "primary")
        dock.clicked.connect(self.dock)
        inner.addWidget(dock, 0, Qt.AlignmentFlag.AlignCenter)
        inner.addStretch(1)
        self._layout.addWidget(self._placeholder)
        self._placeholder.hide()

    @property
    def popped_out(self) -> bool:
        return self._window is not None

    def toggle(self) -> None:
        if self.popped_out:
            self.dock()
        else:
            self.pop_out()

    def pop_out(self) -> None:
        if self._window is not None:
            self._window.raise_()
            self._window.activateWindow()
            return
        window = PopoutWindow(f"{self.window().windowTitle()} - {self._title}", self.window())
        window.layout().addWidget(self._view)  # reparents the live view
        window.closed.connect(self._on_window_closed)
        self._window = window
        self._placeholder.show()
        self._set_state(True)
        window.resize(max(self.width(), 1000), max(self.height(), 760))
        window.show()

    def dock(self) -> None:
        if self._window is not None:
            self._window.close()  # -> _on_window_closed

    def _on_window_closed(self) -> None:
        window, self._window = self._window, None
        if window is None:
            return
        self._layout.insertWidget(0, self._view)
        self._view.show()
        self._placeholder.hide()
        self._set_state(False)
        window.deleteLater()

    def _set_state(self, popped: bool) -> None:
        setter = getattr(self._view, "set_popped_out", None)
        if setter is not None:
            setter(popped)
