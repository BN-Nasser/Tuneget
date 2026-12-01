"""Native desktop window for the Tuneget+ UI, built on Qt WebEngine.

The UI stays the same local web app; this module gives it a real desktop
window with its own icon, title and taskbar entry instead of a browser
tab. Any failure (PyQt6 missing, no display, no GPU stack) makes run()
return False so the caller falls back to opening the page in the browser.
"""
import os
import signal

from . import APP_NAME

_WIDTH, _HEIGHT = 1100, 860


def _icon_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "icon.png")


def available():
    try:
        import PyQt6.QtWebEngineWidgets  # noqa: F401
        return True
    except Exception:
        return False


def run(url, on_close):
    """Open url in a native window and block until the window is closed.

    on_close is called when the window closes. Returns False when no
    native window could be created, so the caller can use the browser.
    """
    try:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QIcon
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtWebEngineWidgets import QWebEngineView
    except Exception:
        return False
    try:
        app = QApplication.instance() or QApplication(["tuneget"])
        app.setApplicationName("tuneget")
        app.setApplicationDisplayName(APP_NAME)
        app.setDesktopFileName("tuneget")  # maps to tuneget.desktop for the launcher icon
        icon = _icon_path()
        if os.path.exists(icon):
            app.setWindowIcon(QIcon(icon))
        view = QWebEngineView()
        view.setWindowTitle(APP_NAME)
        if os.path.exists(icon):
            view.setWindowIcon(QIcon(icon))
        view.resize(_WIDTH, _HEIGHT)
        app.aboutToQuit.connect(on_close)
        # Ctrl+C / SIGTERM close the window and stop the server the same way
        from PyQt6.QtCore import QTimer
        signal.signal(signal.SIGINT, lambda *a: app.quit())
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, lambda *a: app.quit())
        tick = QTimer(); tick.timeout.connect(lambda: None); tick.start(200)  # lets Python see signals
        view.load(QUrl(url))
        view.show()
        app.exec()
        return True
    except Exception:
        return False
