"""Live yt-dlp updates: download the newest yt-dlp wheel into the app data folder, verify it,
prefer it over the bundled copy, and fall back to the bundled copy if it fails a self-check.
Stdlib only, and importable before yt_dlp itself."""
import os, sys, json, time, shutil, hashlib, zipfile, subprocess, threading, urllib.request

PYPI = "https://pypi.org/pypi/yt-dlp/json"
_lock = threading.Lock()
STATE = {"state": "idle", "message": "", "checked": None}


def _base():
    b = os.environ.get("TUNEGET_HOME") or os.path.join(os.path.expanduser("~"), ".tuneget")
    d = os.path.join(b, "ytdlp")
    os.makedirs(d, exist_ok=True)
    return d


def _cfg_path():
    return os.path.join(_base(), "state.json")


def load_cfg():
    try:
        with open(_cfg_path()) as f:
            c = json.load(f)
    except Exception:
        c = {}
    c.setdefault("enabled", True)       # default ON
    c.setdefault("active", None)        # version folder in use
    c.setdefault("bad", [])             # versions that failed the self-check
    c.setdefault("last_check", None)
    c.setdefault("last_message", "")
    return c


def save_cfg(c):
    tmp = _cfg_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(c, f)
    os.replace(tmp, _cfg_path())


def _vt(v):
    return tuple(int("".join(ch for ch in p if ch.isdigit()) or 0) for p in str(v).lstrip("vV").split("."))


def _vdir(v):
    return os.path.join(_base(), "v" + v)


def selfcheck(path=None, timeout=60):
    """Run a fresh interpreter with `path` first on sys.path; yt-dlp must import, report a version,
    build a YoutubeDL and load its extractors. Returns (ok, version_or_error)."""
    code = ("import sys, json\n"
            "import yt_dlp\n"
            "from yt_dlp.extractor import gen_extractor_classes\n"
            "y = yt_dlp.YoutubeDL({'quiet': True})\n"
            "n = len(list(gen_extractor_classes()))\n"
            "assert n > 500, 'only %d extractors' % n\n"
            "assert y.get_info_extractor('Youtube') is not None\n"
            "print(json.dumps({'v': yt_dlp.version.__version__, 'f': yt_dlp.__file__}))\n")
    env = dict(os.environ)
    if path:
        env["PYTHONPATH"] = path + os.pathsep + env.get("PYTHONPATH", "")
    exe = sys.executable
    if getattr(sys, "frozen", False):
        # a frozen build cannot spawn itself as a plain interpreter: check in-process instead
        return _selfcheck_inprocess(path)
    try:
        r = subprocess.run([exe, "-c", code], env=env, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            return False, (r.stderr.strip().splitlines() or ["self-check failed"])[-1][:200]
        j = json.loads(r.stdout.strip().splitlines()[-1])
        if path and not os.path.abspath(j["f"]).startswith(os.path.abspath(path)):
            return False, "self-check loaded a different yt-dlp than expected"
        return True, j["v"]
    except Exception as e:
        return False, str(e)[:200]


def _selfcheck_inprocess(path):
    # Frozen: only validate the files (zip/py syntax) because the live import is done at next start.
    try:
        init = os.path.join(path, "yt_dlp", "__init__.py")
        ver = os.path.join(path, "yt_dlp", "version.py")
        ns = {}
        exec(compile(open(ver).read(), ver, "exec"), ns)
        compile(open(init).read(), init, "exec")
        return True, ns["__version__"]
    except Exception as e:
        return False, str(e)[:200]


def bootstrap():
    """Call BEFORE `import yt_dlp`. Puts the active live copy first on sys.path when enabled and sane."""
    try:
        c = load_cfg()
        v = c.get("active")
        if not (c["enabled"] and v) or v in c["bad"]:
            return None
        d = _vdir(v)
        if not os.path.isfile(os.path.join(d, "yt_dlp", "__init__.py")):
            return None
        if "yt_dlp" in sys.modules:
            return None
        sys.path.insert(0, d)
        # A frozen app (PyInstaller) resolves its bundled copy before sys.path, so also put our own
        # finder first for yt_dlp only. Harmless when not frozen.
        import importlib.machinery as _m

        class _Finder:
            def find_spec(self, name, path=None, target=None):
                if name == "yt_dlp":
                    return _m.PathFinder.find_spec(name, [d])
                if name.startswith("yt_dlp."):
                    return _m.PathFinder.find_spec(name, path)
                return None
        fnd = _Finder()
        sys.meta_path.insert(0, fnd)
        try:
            import yt_dlp  # noqa: F401  (import now so a broken copy is caught here)
            from yt_dlp.extractor import gen_extractor_classes
            assert len(list(gen_extractor_classes())) > 500
        except Exception as e:
            for m in [m for m in sys.modules if m == "yt_dlp" or m.startswith("yt_dlp.")]:
                del sys.modules[m]
            sys.path.remove(d)
            if fnd in sys.meta_path:
                sys.meta_path.remove(fnd)
            c["bad"].append(v)
            c["active"] = None
            c["last_message"] = "Live yt-dlp %s failed to load (%s); using the bundled one." % (v, str(e)[:100])
            save_cfg(c)
            return None
        return v
    except Exception:
        return None


def latest():
    req = urllib.request.Request(PYPI, headers={"User-Agent": "Tuneget+"})
    with urllib.request.urlopen(req, timeout=15) as f:
        j = json.loads(f.read().decode())
    ver = j["info"]["version"]
    for u in j["releases"][ver]:
        if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("none-any.whl"):
            return ver, u["url"], u["digests"]["sha256"], u["size"]
    raise RuntimeError("no wheel found for yt-dlp " + ver)


def running_version():
    try:
        import yt_dlp
        return yt_dlp.version.__version__
    except Exception:
        return None


def check_and_update(force=False):
    """Check PyPI, download + verify the newest wheel, self-check it, and make it the active copy
    (used from the next start). Returns a dict for the UI."""
    with _lock:
        c = load_cfg()
        STATE.update(state="checking", message="Checking for a new yt-dlp...")
        try:
            ver, url, sha, size = latest()
            c["last_check"] = time.time()
            have = c["active"] if c["active"] and c["active"] not in c["bad"] else None
            cur = have or running_version() or "0"
            if _vt(ver) <= _vt(cur):
                msg = "yt-dlp %s is up to date." % cur
                c["last_message"] = msg; save_cfg(c)
                STATE.update(state="done", message=msg, checked=c["last_check"])
                return {"ok": True, "updated": False, "version": cur, "message": msg}
            if ver in c["bad"]:
                msg = "yt-dlp %s failed the self-check earlier; staying on %s." % (ver, cur)
                STATE.update(state="done", message=msg, checked=c["last_check"])
                return {"ok": True, "updated": False, "version": cur, "message": msg}
            STATE.update(state="downloading", message="Downloading yt-dlp %s..." % ver)
            tmp = os.path.join(_base(), "dl-" + ver + ".whl")
            req = urllib.request.Request(url, headers={"User-Agent": "Tuneget+"})
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as out:
                while True:
                    b = r.read(65536)
                    if not b:
                        break
                    h.update(b); out.write(b)
            if h.hexdigest() != sha:
                os.remove(tmp)
                raise RuntimeError("download failed the SHA-256 check")
            dest = _vdir(ver)
            stage = dest + ".new"
            shutil.rmtree(stage, ignore_errors=True)
            os.makedirs(stage)
            with zipfile.ZipFile(tmp) as z:
                for n in z.namelist():
                    if n.startswith("yt_dlp/") or n.startswith("yt_dlp_"):
                        p = os.path.realpath(os.path.join(stage, n))
                        if not p.startswith(os.path.realpath(stage) + os.sep):
                            raise RuntimeError("unsafe path in wheel")
                        z.extract(n, stage)
            os.remove(tmp)
            STATE.update(state="checking", message="Testing yt-dlp %s..." % ver)
            ok, info = selfcheck(stage)
            if not ok:
                shutil.rmtree(stage, ignore_errors=True)
                c["bad"].append(ver)
                msg = "yt-dlp %s failed the self-check (%s). Kept %s." % (ver, info, cur)
                c["last_message"] = msg; save_cfg(c)
                STATE.update(state="error", message=msg, checked=c["last_check"])
                return {"ok": False, "updated": False, "version": cur, "message": msg}
            shutil.rmtree(dest, ignore_errors=True)
            os.replace(stage, dest)
            old = c["active"]
            c["active"] = ver
            msg = "yt-dlp updated %s -> %s. It is used from the next start of Tuneget+." % (cur, ver)
            c["last_message"] = msg; save_cfg(c)
            if old and old != ver:
                shutil.rmtree(_vdir(old), ignore_errors=True)
            STATE.update(state="done", message=msg, checked=c["last_check"])
            return {"ok": True, "updated": True, "version": ver, "from": cur, "restart": True, "message": msg}
        except Exception as e:
            msg = "yt-dlp update check failed: %s" % str(e)[:160]
            c["last_message"] = msg; save_cfg(c)
            STATE.update(state="error", message=msg)
            return {"ok": False, "updated": False, "message": msg}


def set_enabled(on):
    c = load_cfg(); c["enabled"] = bool(on); save_cfg(c)
    return status()


def status():
    c = load_cfg()
    return {"enabled": c["enabled"], "active": c["active"], "running": running_version(),
            "last_check": c["last_check"], "last_message": c["last_message"], "bad": c["bad"],
            "state": STATE["state"], "message": STATE["message"]}


def start_background(interval_hours=6):
    """Check shortly after start, then every `interval_hours`, while enabled."""
    def loop():
        time.sleep(20)
        while True:
            try:
                if load_cfg()["enabled"]:
                    check_and_update()
            except Exception:
                pass
            time.sleep(interval_hours * 3600)
    threading.Thread(target=loop, daemon=True).start()
