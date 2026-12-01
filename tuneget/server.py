import json, os, shutil, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from . import APP_NAME, __version__, core, update

WEB = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(__file__)), "tuneget", "web") \
    if getattr(sys, "_MEIPASS", None) else os.path.join(os.path.dirname(__file__), "web")
MGR = SUBS = None
from . import ytdlp_live
YTDLP_STATE = {"state": "idle", "message": ""}


def open_folder(path):
    path = path if os.path.isdir(path) else os.path.dirname(path)
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def open_window(url):
    """App-style window (no tabs/address bar) when Chrome/Edge/Chromium exists, else the default browser."""
    cands = ["google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome", "msedge"]
    if sys.platform.startswith("win"):
        for base in (os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("LOCALAPPDATA", "")):
            for rel in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
                f = os.path.join(base, rel)
                if os.path.exists(f):
                    cands.insert(0, f)
    for c in cands:
        exe = c if os.path.isabs(c) else shutil.which(c)
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1100,860"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    webbrowser.open(url)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/state":
            return self._send(200, {"jobs": MGR.snapshot(), "update": update.STATE, "ytdlp": YTDLP_STATE})
        if self.path == "/api/config":
            # Lightweight: no network calls here (the Health tab fetches
            # /api/diagnostics separately, where the slow checks belong).
            return self._send(200, {"app": APP_NAME, "version": __version__, "outdir": core.default_dir(),
                                    "ffmpeg": core.HAS_FFMPEG, "video_q": core.VIDEO_QUALITIES,
                                    "audio_fmt": core.AUDIO_FORMATS, "bitrates": core.AUDIO_BITRATES,
                                    "sponsorblock_modes": ["off", "mark", "remove", "chapter"],
                                    "sb_cats": core.SB_ALL_CATS, "sb_default_cats": core.SB_DEFAULT_CATS,
                                    "downloaders": ["auto", "native", "aria2c"],
                                    "containers": ["mp4", "mkv", "webm"],
                                    "name_templates": core.NAME_TEMPLATES,
                                    "aria2c": core.HAS_ARIA2C, "aria2c_version": core._aria2c_version(),
                                    "sponsorblock_ok": None,
                                    "player_clients": ["android", "default (web family)"],
                                    "ytdlp_latest": None,
                                    "ytdlp_update": False,
                                    "settings": {k: core.SETTINGS.get(k) for k in core._PERSISTENT_SETTINGS}})
        if self.path == "/api/history":
            return self._send(200, {"items": MGR.store.history()})
        if self.path == "/api/update/check":
            return self._send(200, update.check())
        if self.path == "/api/ytdlp/status":
            return self._send(200, dict(YTDLP_STATE, **ytdlp_live.status()))
        if self.path in ("/icon.png", "/favicon.ico"):
            return self._send(200, open(os.path.join(WEB, "icon.png"), "rb").read(), "image/png")
        if self.path == "/api/selftest":
            return self._send(200, ST)
        if self.path == "/api/diagnostics":
            return self._send(200, core.diagnostics())
        if self.path == "/api/subs":
            return self._send(200, {"items": SUBS.list()})
        if self.path in ("/", "/index.html"):
            html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read().replace("__APP__", APP_NAME)
            return self._send(200, html.encode(), "text/html")
        self._send(404, {"error": "not found"})

    def do_POST(self):
        # CSRF / DNS-rebinding guard: exact loopback Host, same-origin Origin if sent,
        # and a JSON content type (a cross-site form or text/plain POST cannot set it
        # without a CORS preflight, which this server never approves).
        def _loop(h):
            h = (h or "").strip().lower()
            if h.startswith("["):
                name = h[1:].split("]")[0]
            else:
                name = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
            return name in ("127.0.0.1", "localhost", "::1")
        if not _loop(self.headers.get("Host", "")):
            return self._send(403, {"error": "forbidden"})
        org = self.headers.get("Origin")
        if org is not None and not _loop(org.split("://", 1)[-1]):
            return self._send(403, {"error": "forbidden"})
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            return self._send(415, {"error": "JSON only"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > 4_000_000:
                raise ValueError
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad request"})
        try:
            return self._route(d)
        except Exception as e:
            return self._send(422, {"error": str(e)[:300]})

    def _route(self, d):
        p, S = self.path, self._send
        if p == "/api/quit":    # a newer launcher replaces this instance
            S(200, {"ok": True})
            def _bye():
                time.sleep(0.3)
                try:
                    MGR.cancel()
                except Exception:
                    pass
                from . import desktop as _d
                _d.reap_children()
                os._exit(0)
            threading.Thread(target=_bye, daemon=True).start()
            return
        if p == "/api/add":
            opts = {k: d[k] for k in ("format_id", "subs", "split_chapters", "ratelimit_kbps", "run_at", "force",
                                     "playlist_items", "min_duration", "max_duration", "title_filter",
                                     "sections", "video_password", "username", "password", "extra_args",
                                     "fps", "format_sort", "container", "sponsorblock", "sb_cats",
                                     "downloader", "concurrent_fragments", "write_meta", "name_template",
                                     "date_after", "date_before", "max_downloads", "break_on_existing", "template",
                                     "remove_chapters", "recode_video", "remux_video", "sub_auto", "sub_format",
                                     "netrc", "twofactor", "wait_for_video", "min_views", "max_age_limit")
                    if d.get(k) is not None and d.get(k) != ""}
            return S(200, MGR.add(d.get("urls") or [], d.get("mode", "video"), d.get("quality", "best"), d.get("afmt", "mp3"),
                                  str(d.get("bitrate", "192")), d.get("outdir") or None, **opts))
        if p == "/api/update/download":
            return S(200, update.start_download(os.path.join(core.default_dir(), "updates")))
        if p == "/api/update/open":
            f = update.STATE.get("file")
            if f and os.path.exists(f):
                import subprocess
                if sys.platform.startswith("win"):
                    os.startfile(os.path.dirname(f))
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", os.path.dirname(f)])
                else:
                    subprocess.Popen(["xdg-open", os.path.dirname(f)])
            return S(200, {"ok": bool(f)})
        if p == "/api/ytdlp/update":
            if YTDLP_STATE.get("state") == "updating":
                return S(200, YTDLP_STATE)
            YTDLP_STATE.update(state="updating", message="Updating yt-dlp...")
            def work():
                r = ytdlp_live.check_and_update()
                YTDLP_STATE.update(state="done" if r["ok"] else "error", message=r["message"],
                                   restart=bool(r.get("restart")))
            threading.Thread(target=work, daemon=True).start()
            return S(200, YTDLP_STATE)
        if p == "/api/ytdlp/auto":
            return S(200, ytdlp_live.set_enabled(bool(d.get("enabled"))))
        if p == "/api/sponsorblock/check":
            vid = (d.get("video_id") or "").strip()
            if not vid:
                url = d.get("url") or ""
                import re as _re
                m = _re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url)
                vid = m.group(1) if m else url
            return S(200, core.sponsorblock_check(vid))
        if p == "/api/selftest":
            if ST.get("running"):
                return S(200, ST)
            ST.update(running=True, results=[], current="", started=time.time())
            def work():
                from . import selftest
                def prog(n, st, m):
                    ST["current"] = n if st == "running" else ""
                    if st != "running":
                        ST["results"].append({"name": n, "status": st, "message": m})
                try:
                    selftest.run(prog)
                finally:
                    ST["running"] = False
            threading.Thread(target=work, daemon=True).start()
            return S(200, ST)
        if p == "/api/preview":
            return S(200, {"items": core.preview(d.get("urls") or [])})
        if p == "/api/preview/start":
            import uuid
            urls = d.get("urls") or []
            sid = uuid.uuid4().hex[:12]
            sess = {"items": [], "total": len(urls), "finished": False}
            PREVIEWS[sid] = sess
            def _run():
                from concurrent.futures import ThreadPoolExecutor, as_completed
                try:
                    with ThreadPoolExecutor(max_workers=4) as ex:
                        futs = [ex.submit(core.preview, [u]) for u in urls]
                        for f in as_completed(futs):
                            try:
                                item = f.result()[0]
                            except Exception as e:
                                item = {"url": "?", "error": str(e)}
                            sess["items"].append(item)
                finally:
                    sess["finished"] = True
            threading.Thread(target=_run, daemon=True).start()
            return S(200, {"id": sid, "total": len(urls)})
        if p == "/api/preview/status":
            sess = PREVIEWS.get(d.get("id") or "")
            if not sess:
                return S(404, {"error": "unknown preview"})
            return S(200, {"done": len(sess["items"]), "total": sess["total"],
                           "finished": sess["finished"], "items": sess["items"]})
        if p == "/api/analyze":
            return S(200, core.analyze(d["url"]))
        if p == "/api/search":
            return S(200, {"items": core.search_youtube(d["q"])})
        if p == "/api/import":
            urls, res = core.parse_import_list(d.get("content", ""))
            opts = {k: d[k] for k in ("run_at", "ratelimit_kbps") if d.get(k)}
            r = MGR.add(urls, d.get("mode", "video"), d.get("quality", "best"), d.get("afmt", "mp3"),
                        str(d.get("bitrate", "192")), d.get("outdir") or None, **opts) if urls else {"added": [], "errors": [], "skipped": []}
            return S(200, {"total": len(res), "queued": len(r["added"]), "invalid": sum(x["status"] == "invalid" for x in res),
                           "results": res, "errors": r["errors"], "skipped": r["skipped"]})
        if p == "/api/cancel":
            MGR.cancel(d.get("id")); return S(200, {})
        if p == "/api/pause":
            MGR.pause(d["id"]); return S(200, {})
        if p == "/api/resume":
            MGR.resume(d["id"]); return S(200, {})
        if p == "/api/retry":
            MGR.retry(d["id"]); return S(200, {})
        if p == "/api/retry-failed":
            return S(200, {"retried": MGR.retry_failed()})
        if p == "/api/mkdir":
            base = d.get("base") or core.default_dir()
            name = " ".join("".join(c for c in str(d.get("name") or "") if c not in '/\\<>:"|?*' and ord(c) >= 32).split()).strip(".")
            if not name:
                return S(400, {"error": "bad folder name"})
            path = os.path.join(base, name)
            os.makedirs(path, exist_ok=True)
            return S(200, {"folder": path})
        if p == "/api/pick":
            from . import desktop as _dk
            pdir = getattr(_dk, "PICK_DIR", None)
            if not pdir:
                return S(200, {"folder": None, "reason": "no_window"})
            resp = os.path.join(pdir, "response")
            try:
                with open(os.path.join(pdir, "start"), "w") as fh:
                    fh.write(d.get("start") or core.default_dir())
                if os.path.exists(resp):
                    os.remove(resp)
                with open(os.path.join(pdir, "request"), "w") as fh:
                    fh.write("1")
            except OSError:
                return S(200, {"folder": None, "reason": "no_window"})
            for _ in range(600):
                if os.path.exists(resp):
                    folder = open(resp).read().strip()
                    os.remove(resp)
                    return S(200, {"folder": folder or None})
                time.sleep(0.2)
            return S(200, {"folder": None, "reason": "timeout"})
        if p == "/api/clear":
            MGR.clear_finished(); return S(200, {})
        if p == "/api/history/clear":
            MGR.store.clear_history(); return S(200, {})
        if p == "/api/subs/add":
            return S(200, SUBS.add(d["url"], d.get("interval", 3600), d.get("mode", "video"), d.get("quality", "best"), d.get("afmt", "mp3")))
        if p == "/api/subs/remove":
            SUBS.remove(d["id"]); return S(200, {})
        if p == "/api/subs/check":
            rows = [r for r in MGR.store.q("SELECT * FROM subs WHERE id=?", (d["id"],))]
            return S(200, {"new": SUBS.check(rows[0]) if rows else []})
        if p == "/api/media-refresh":
            return S(200, core.refresh_media_server(d["kind"]))
        if p == "/api/open-folder":
            open_folder(d["path"]); return S(200, {})
        if p == "/api/cookies/import":
            txt = str(d.get("text") or "").replace("\r\n", "\n").strip()
            rows = [l for l in txt.split("\n") if l and not l.startswith("#") and l.count("\t") >= 6]
            if not rows or len(txt) > 2_000_000:
                return S(400, {"error": "That does not look like a cookies.txt file (Netscape format, tab-separated lines)."})
            from . import store as _st
            path = os.path.join(_st.data_dir(), "cookies.txt")
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
                fh.write("# Netscape HTTP Cookie File\n" + txt + "\n")
            core.SETTINGS["cookies_file"] = path
            core.save_settings(MGR.store)
            return S(200, {"path": path, "cookies": len(rows)})
        if p == "/api/settings":
            for k in core._PERSISTENT_SETTINGS:
                if k in d:
                    v = d[k]
                    if v == "" and k in ("cookies_file", "cookies_browser", "format_sort", "name_template", "proxy", "po_token", "player_clients", "source_address", "geo_bypass_country", "user_agent", "referer"):
                        v = None
                    if v == "" and k == "ratelimit":
                        v = None
                    if k == "templates":
                        v = {str(n): a for n, a in (v or {}).items() if isinstance(a, dict) and str(n).strip()} if isinstance(v, dict) else {}
                    if k == "headers":
                        v = {str(a): str(b) for a, b in v.items()} if isinstance(v, dict) and v else None
                    core.SETTINGS[k] = v
            core.save_settings(MGR.store)
            return S(200, {k: core.SETTINGS.get(k) for k in core._PERSISTENT_SETTINGS})
        S(404, {"error": "not found"})


ST = {"running": False, "results": [], "current": ""}


def _is_tuneget_running(port):
    """True when a Tuneget+ server already answers on 127.0.0.1:port."""
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=2) as r:
            cfg = json.loads(r.read(65536))
        return cfg.get("app") == APP_NAME
    except Exception:
        return False


def _port_free(port):
    import socket
    sk = socket.socket()
    try:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # same as the server: ignore TIME_WAIT
        sk.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sk.close()


def _pids_on_port(port):
    """Pids that listen on 127.0.0.1:port (Linux /proc); empty elsewhere."""
    inodes = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(f) as fh:
                next(fh)
                for line in fh:
                    c = line.split()
                    if c[3] == "0A" and int(c[1].rsplit(":", 1)[1], 16) == port:
                        inodes.add(c[9])
        except (OSError, StopIteration, ValueError, IndexError):
            continue
    pids = []
    if inodes:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                for fd in os.listdir("/proc/%s/fd" % name):
                    try:
                        if os.readlink("/proc/%s/fd/%s" % (name, fd)).strip("socket:[]") in inodes:
                            pids.append(int(name))
                            break
                    except OSError:
                        continue
            except OSError:
                continue
    return pids


def _replace_instance(port):
    """Stop the Tuneget+ already serving on port (a stale one with no window, or an idle
    one) so a fresh one can take over. True when the port is free afterwards."""
    import signal
    url = f"http://127.0.0.1:{port}"
    try:
        import urllib.request
        rq = urllib.request.Request(url + "/api/quit", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(rq, timeout=3).read()
    except Exception:
        pass   # an older version has no /api/quit: fall through to the process lookup
    for _ in range(20):
        if _port_free(port):
            return True
        time.sleep(0.25)
    me = os.getpid()
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        for pid in _pids_on_port(port):
            if pid == me:
                continue
            try:
                with open("/proc/%d/cmdline" % pid, "rb") as fh:
                    if b"tuneget" not in fh.read():
                        continue   # never kill an unrelated program
                os.kill(pid, sig)
            except OSError:
                continue
        for _ in range(12):
            if _port_free(port):
                return True
            time.sleep(0.25)
    return _port_free(port)


PREVIEWS = {}


def serve(port=8765, open_browser=True, allow_browser=False):
    global MGR, SUBS
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)  # local only
    except OSError as e:
        if e.errno != 98:  # address already in use
            raise
        url = f"http://127.0.0.1:{port}"
        if _is_tuneget_running(port):
            from . import desktop as _dk
            if open_browser and not _dk._active_downloads(url):
                # a leftover instance (often with no window) must never block a launch: replace it
                print(f"{APP_NAME} was already running at {url} without downloads; replacing it with a fresh window.")
                if _replace_instance(port):
                    return serve(port, open_browser, allow_browser)
            # downloads are running there (or it could not be stopped): open another window on that instance
            print(f"{APP_NAME} is already running at {url}; opening a window on it.")
            if open_browser:
                from . import desktop
                if desktop.run(url, lambda: None):   # the other server stays alive
                    return 0
                if allow_browser:
                    open_window(url)
                    return 0
                desktop.show_failure("Tuneget+ could not open its window (no display or Qt WebEngine failed to load).")
                return 2
            return 0
        # another program owns the port: take a free one instead of crashing
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
        s.close()
        print(f"port {port} is in use by another program; using port {free} instead")
        port = free
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    core.load_settings(core.Store())
    MGR = core.Manager()
    SUBS = core.Subscriptions(MGR)
    ytdlp_live.start_background()
    url = f"http://127.0.0.1:{port}"
    print(f"{APP_NAME} running at {url}  (Ctrl+C to stop)")
    if not open_browser:
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    server = threading.Thread(target=srv.serve_forever, daemon=True)
    done = threading.Event()

    def stop():
        if not done.is_set():
            done.set()
            srv.shutdown()

    server.start()
    from . import desktop
    if desktop.run(url, stop):
        # native window closed -> stop the local server cleanly
        stop()
        server.join(timeout=5)
        try:
            MGR.cancel()   # stop every running and queued download
        except Exception:
            pass
        from . import desktop as _d
        _d.reap_children()   # ffmpeg, aria2c and anything else we started
        print("window closed, server stopped")
        sys.stdout.flush()
        os._exit(0)   # nothing may keep the app running after its window is gone
    # no native window available (no display or PyQt6 missing)
    if not allow_browser:
        desktop.show_failure("Tuneget+ could not open its window (no display or Qt WebEngine failed to load).")
        stop()
        server.join(timeout=5)
        return 2
    threading.Timer(0.1, lambda: open_window(url)).start()
    try:
        while not done.is_set():
            done.wait(0.5)
        pass
    except KeyboardInterrupt:
        pass
    stop()
    server.join(timeout=5)
    return 0
