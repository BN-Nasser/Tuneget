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


def descendants(pid):
    """Pids of every process below pid (Linux /proc); empty elsewhere."""
    kids = {}
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open("/proc/%s/stat" % name) as fh:
                    rest = fh.read().rsplit(")", 1)[1].split()
                kids.setdefault(int(rest[1]), []).append(int(name))
            except (OSError, IndexError, ValueError):
                continue
    except OSError:
        return []
    out, todo = [], [pid]
    while todo:
        for k in kids.get(todo.pop(), []):
            out.append(k)
            todo.append(k)
    return out


def reap_children():
    """Kill every process this one started (ffmpeg, aria2c, Qt helpers) so nothing outlives the app."""
    import time
    pids = descendants(os.getpid())
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        for p in pids:
            try:
                os.kill(p, sig)
            except OSError:
                pass
        if sig == signal.SIGTERM:
            time.sleep(0.3)
    if os.name == "nt":
        try:
            import subprocess
            subprocess.run(["taskkill", "/PID", str(os.getpid()), "/T", "/F"], capture_output=True, timeout=5)
        except Exception:
            pass


def _active_downloads(url):
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/api/state", timeout=2) as r:
            jobs = json.load(r).get("jobs", [])
        return sum(1 for j in jobs if j.get("state") in ("queued", "downloading", "processing", "paused"))
    except Exception:
        return 0


def error_dialog_main(msg):
    """Child process: show msg in a small native dialog (QtWidgets only, no WebEngine)."""
    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication(["tuneget"])
        app.setApplicationName("tuneget")
        QMessageBox.critical(None, APP_NAME, msg)
        return 0
    except Exception:
        return 1


def show_failure(msg, dialog=True):
    """Never fail silently: print, keep a log, and when no terminal is attached
    (launched from the icon) show a dialog or a notification."""
    import subprocess
    print(msg, file=sys.stderr)
    try:
        d = os.path.join(os.path.expanduser("~"), ".tuneget")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "last-error.log"), "a") as fh:
            import time
            fh.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass
    try:
        if LAST_FAILURE:
            with open(os.path.join(os.path.expanduser("~"), ".tuneget", "last-error.log"), "a") as fh:
                fh.write("  window attempts:\n    " + "\n    ".join(LAST_FAILURE) + "\n")
    except OSError:
        pass
    if not dialog:
        try:
            import shutil
            if shutil.which("notify-send"):
                subprocess.Popen(["notify-send", APP_NAME, msg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        return
    try:
        if sys.stderr.isatty() or sys.stdin.isatty():
            return
    except Exception:
        pass
    text = msg + "\n\nDetails are saved in ~/.tuneget/last-error.log"
    if getattr(sys, "frozen", False):
        base = [sys.executable, "--tg-error", text]
    else:
        base = [sys.executable, "-m", "tuneget", "--tg-error", text]
    for cmd in (base, ["zenity", "--error", "--title", APP_NAME, "--text", text],
                ["notify-send", APP_NAME, text], ["xmessage", text]):
        try:
            if subprocess.run(cmd, timeout=120, capture_output=True).returncode == 0:
                return
        except Exception:
            continue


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
        from PyQt6.QtCore import QUrl, Qt
        from PyQt6.QtGui import QIcon
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtWebEngineWidgets import QWebEngineView
    except ImportError as e:
        print("no native window: PyQt6 / Qt WebEngine could not be loaded (%s)." % e, file=sys.stderr)
        if os.environ.get("SNAP"):
            print("this is a packaging fault in the snap; please report it: https://github.com/BN-Nasser/TunegetPlus/issues", file=sys.stderr)
        else:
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
        # must equal the installed .desktop file id so the dock groups the window under the Tuneget+ icon:
        # deb installs tuneget.desktop, a snap installs <instance>_tuneget.desktop
        snap = os.environ.get("SNAP_INSTANCE_NAME")
        app.setDesktopFileName(snap + "_tuneget" if snap else "tuneget")
        icon = _icon_path()
        if os.path.exists(icon):
            app.setWindowIcon(QIcon(icon))
        state = {"dlg": None, "quitting": False}

        class _Win(QWebEngineView):
            def closeEvent(self, ev):
                if not state["quitting"]:
                    n = _active_downloads(url)
                    if n:
                        from PyQt6.QtWidgets import QMessageBox
                        box = QMessageBox(self)
                        box.setWindowTitle(APP_NAME)
                        box.setIcon(QMessageBox.Icon.Question)
                        box.setText("%d download%s still running." % (n, "" if n == 1 else "s"))
                        box.setInformativeText("Quit anyway and stop %s?" % ("it" if n == 1 else "them"))
                        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                        box.setDefaultButton(QMessageBox.StandardButton.No)
                        if box.exec() != QMessageBox.StandardButton.Yes:
                            ev.ignore()
                            return
                    state["quitting"] = True
                dlg = state["dlg"]
                if dlg is not None:
                    try:
                        dlg.done(0)   # a folder dialog must never keep the app alive
                    except Exception:
                        pass
                ev.accept()
                QApplication.instance().quit()

        view = _Win()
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
        ppid0 = os.getppid()
        watch = QTimer()
        watch.timeout.connect(lambda: os.getppid() != ppid0 and app.quit())  # parent gone: never linger
        watch.start(1000)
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
                if state["dlg"] is not None:
                    return
                dlg = QFileDialog(view, APP_NAME + " - choose download folder", start)
                dlg.setFileMode(QFileDialog.FileMode.Directory)
                dlg.setOption(QFileDialog.Option.ShowDirsOnly, True)
                dlg.setWindowModality(Qt.WindowModality.NonModal)   # the main window must stay closable
                state["dlg"] = dlg

                def _done(result, dlg=dlg):
                    sel = dlg.selectedFiles() if result else []
                    state["dlg"] = None
                    with open(os.path.join(pick_dir, "response"), "w") as fh:
                        fh.write(sel[0] if sel else "")
                dlg.finished.connect(_done)
                dlg.show(); dlg.raise_(); dlg.activateWindow()
            tick.timeout.connect(_poll_pick)
        view.load(QUrl(url))
        view.show()
        app.exec()
        return True
    except Exception:
        return False


def window_main(url):
    """Entry point of the child process that owns the Qt window.

    Exits hard once the window is closed: Qt WebEngine teardown at interpreter
    shutdown can hang, which would leave a windowless process running."""
    rc = 0 if _window(url, lambda: None) else 3
    try:
        reap_children()
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(rc)


def _variants():
    """Environment variants tried in order until a native window stays up.

    On a Wayland session the Qt Wayland plugin can fail inside a snap or with an odd
    compositor; XWayland (xcb) nearly always works, and software rendering covers
    machines whose GPU stack (GBM / Vulkan / DRI) cannot be used."""
    base_flags = "--no-sandbox --disable-dev-shm-usage"
    gpu_off = base_flags + " --disable-gpu --disable-vulkan"
    soft = {"QT_QUICK_BACKEND": "software", "LIBGL_ALWAYS_SOFTWARE": "1", "QT_XCB_GL_INTEGRATION": "none"}
    has_x = bool(os.environ.get("DISPLAY"))
    has_wl = bool(os.environ.get("WAYLAND_DISPLAY"))
    out = []
    if has_x:
        out.append(("xcb", {"QT_QPA_PLATFORM": "xcb", "QTWEBENGINE_CHROMIUM_FLAGS": gpu_off}))
    if has_wl:
        out.append(("wayland", {"QT_QPA_PLATFORM": "wayland", "QTWEBENGINE_CHROMIUM_FLAGS": gpu_off}))
    if has_x:
        out.append(("xcb, software rendering", dict(soft, QT_QPA_PLATFORM="xcb", QTWEBENGINE_CHROMIUM_FLAGS=gpu_off)))
    if has_wl:
        out.append(("wayland, software rendering", dict(soft, QT_QPA_PLATFORM="wayland", QTWEBENGINE_CHROMIUM_FLAGS=gpu_off)))
    out.append(("automatic, software rendering", dict(soft, QTWEBENGINE_CHROMIUM_FLAGS=gpu_off)))
    return out


LAST_FAILURE = []   # tail of the stderr of the last failed window attempts, for the error log


def _attempt(url, env_extra, label):
    """Start one window child. Returns 'closed' (window ran and was closed), 'stopped' (we were
    told to stop) or 'failed' (child died early: try the next variant)."""
    import subprocess
    import threading
    import time
    env = dict(os.environ, TG_PICK_DIR=PICK_DIR)
    env.update(env_extra)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--tg-window", url]
    else:
        cmd = [sys.executable, "-m", "tuneget", "--tg-window", url]
    started = time.time()
    tail = []
    child = subprocess.Popen(cmd, env=env, stderr=subprocess.PIPE, text=True, errors="replace")

    def _pump():
        for line in child.stderr:
            sys.stderr.write(line)
            tail.append(line.rstrip())
            del tail[:-25]
    t = threading.Thread(target=_pump, daemon=True)
    t.start()
    stopping = []

    def _stop(*_a):
        stopping.append(1)
        try:
            child.terminate()
        except Exception:
            pass
    if hasattr(signal, "SIGTERM"):
        try:
            signal.signal(signal.SIGTERM, _stop)
        except ValueError:
            pass
    try:
        child.wait()
    except KeyboardInterrupt:
        try:
            child.terminate()
            child.wait(timeout=5)
        except Exception:
            pass
        return "stopped"
    t.join(timeout=2)
    if stopping:
        return "stopped"
    if child.returncode != 0 and time.time() - started < 25:
        LAST_FAILURE.append("[%s] " % label + " | ".join(l for l in tail if l)[-600:])
        return "failed"
    return "closed"


def run(url, on_close):
    """Open url in a native window and block until the window is closed.

    The window lives in a child process: Qt aborts the whole process when a
    platform library is missing, and that must not take the app down. Several
    environment variants are tried (xcb, wayland, software rendering). When
    none works this returns False so the caller can open the page in the
    browser instead. on_close is called when the window has closed.
    """
    import tempfile
    global PICK_DIR
    PICK_DIR = tempfile.mkdtemp(prefix="tuneget-pick-")
    del LAST_FAILURE[:]
    try:
        variants = _variants()
        for n, (label, extra) in enumerate(variants):
            if n:
                print("Tuneget+: window attempt %d failed, trying %s ..." % (n, label), file=sys.stderr)
            res = _attempt(url, extra, label)
            if res in ("closed", "stopped"):
                on_close()
                return True
    except KeyboardInterrupt:
        on_close()
        return True
    except Exception as e:
        LAST_FAILURE.append("launcher error: %s" % e)
    return False
