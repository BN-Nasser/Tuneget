import json, os, shutil, subprocess, sys, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from . import APP_NAME, __version__, core, update

WEB = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(__file__)), "tuneget", "web") \
    if getattr(sys, "_MEIPASS", None) else os.path.join(os.path.dirname(__file__), "web")
MGR = SUBS = None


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
            return self._send(200, {"jobs": MGR.snapshot(), "update": update.STATE})
        if self.path == "/api/config":
            return self._send(200, {"app": APP_NAME, "version": __version__, "outdir": core.default_dir(),
                                    "ffmpeg": core.HAS_FFMPEG, "video_q": core.VIDEO_QUALITIES,
                                    "audio_fmt": core.AUDIO_FORMATS, "bitrates": core.AUDIO_BITRATES})
        if self.path == "/api/history":
            return self._send(200, {"items": MGR.store.history()})
        if self.path == "/api/update/check":
            return self._send(200, update.check())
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
        host = self.headers.get("Host", "")
        if not host.startswith(("127.0.0.1", "localhost")):
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        d = json.loads(self.rfile.read(n) or b"{}")
        try:
            return self._route(d)
        except Exception as e:
            return self._send(422, {"error": str(e)[:300]})

    def _route(self, d):
        p, S = self.path, self._send
        if p == "/api/add":
            opts = {k: d[k] for k in ("format_id", "subs", "split_chapters", "ratelimit_kbps", "run_at", "force") if d.get(k)}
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
        if p == "/api/settings":
            for k in ("cookies_file", "cookies_browser", "ratelimit", "embed", "chapters", "skip_known"):
                if k in d:
                    core.SETTINGS[k] = d[k] or None if k not in ("embed", "chapters", "skip_known") else bool(d[k])
            return S(200, core.SETTINGS)
        S(404, {"error": "not found"})


ST = {"running": False, "results": [], "current": ""}


def serve(port=8765, open_browser=True):
    global MGR, SUBS
    MGR = core.Manager()
    SUBS = core.Subscriptions(MGR)
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)  # local only
    url = f"http://127.0.0.1:{port}"
    print(f"{APP_NAME} running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.6, lambda: open_window(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
