"""Native desktop window for the Tuneget+ UI, built on Qt WebEngine.

The UI stays the same local web app; this module gives it a real desktop
window with its own icon, title and taskbar entry instead of a browser
tab. Any failure (PyQt6 missing, no display, no GPU stack) makes run()
return False so the caller falls back to opening the page in the browser.
"""
import os
import signal
import sys

from . import APP_NAME

_WIDTH, _HEIGHT = 1100, 860

PICK_DIR = None  # set while a native window is up; /api/pick uses it for the folder dialog


def _icon_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "icon.png")


def available():
    try:
        import PyQt6.QtWebEngineWidgets  # noqa: F401
        return True
    except Exception:
        return False


def _window(url, on_close):
    """Create the Qt window in this process and block until it is closed."""
    try:
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QIcon
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        print("no native window: PyQt6 / Qt WebEngine is not installed.", file=sys.stderr)
        print("fix it with:  pip install -U tuneget   (pulls PyQt6 and PyQt6-WebEngine)", file=sys.stderr)
        print("on Ubuntu the deb or snap already has the window built in:  sudo apt install tuneget  or  sudo snap install tuneget", file=sys.stderr)
        return False
    except Exception as e:
        print(f"no native window ({e}); run with --browser to use the browser instead", file=sys.stderr)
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
        pick_dir = os.environ.get("TG_PICK_DIR")
        if pick_dir:
            from PyQt6.QtWidgets import QFileDialog

            def _poll_pick():
                req = os.path.join(pick_dir, "request")
                if not os.path.exists(req):
                    return
                try:
                    os.remove(req)
                except OSError:
                    return
                try:
                    start = open(os.path.join(pick_dir, "start")).read().strip() or os.path.expanduser("~")
                except OSError:
                    start = os.path.expanduser("~")
                path = QFileDialog.getExistingDirectory(view, APP_NAME + " - choose download folder", start)
                with open(os.path.join(pick_dir, "response"), "w") as fh:
                    fh.write(path or "")
            tick.timeout.connect(_poll_pick)
        view.load(QUrl(url))
        view.show()
        app.exec()
        return True
    except Exception:
        return False


def window_main(url):
    """Entry point of the child process that owns the Qt window."""
    return 0 if _window(url, lambda: None) else 3


def run(url, on_close):
    """Open url in a native window and block until the window is closed.

    The window lives in a child process: Qt aborts the whole process when a
    platform library is missing, and that must not take the app down. When
    the child dies early (no display, missing Qt libs) this returns False so
    the caller opens the page in the browser instead. on_close is called
    when the window has closed.
    """
    import subprocess
    import sys
    import tempfile
    import time
    global PICK_DIR
    PICK_DIR = tempfile.mkdtemp(prefix="tuneget-pick-")
    env = dict(os.environ, TG_PICK_DIR=PICK_DIR)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--tg-window", url]
    else:
        cmd = [sys.executable, "-m", "tuneget", "--tg-window", url]
    import signal
    started = time.time()
    stopping = []
    try:
        child = subprocess.Popen(cmd, env=env)

        def _stop(*_a):
            stopping.append(1)
            try:
                child.terminate()
            except Exception:
                pass
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _stop)
        child.wait()
    except KeyboardInterrupt:
        try:
            child.terminate()
            child.wait(timeout=5)
        except Exception:
            pass
        on_close()
        return True
    except Exception:
        return False
    if stopping:
        on_close()
        return True
    if child.returncode != 0 and time.time() - started < 20:
        return False
    on_close()
    return True
