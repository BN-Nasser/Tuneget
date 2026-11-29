import os, re, shutil, threading, time, queue, itertools
import yt_dlp, json, datetime
from . import spotify
from .store import Store

VIDEO_QUALITIES = ["best", "2160", "1440", "1080", "720", "480", "360", "240"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "best"]
AUDIO_BITRATES = ["320", "256", "192", "128"]
HAS_FFMPEG = shutil.which("ffmpeg") is not None
SETTINGS = {"cookies_file": None, "cookies_browser": None, "ratelimit": None, "embed": True, "chapters": True, "skip_known": True}  # optional, helps when YouTube asks "confirm you're not a bot"


def default_dir():
    d = os.path.join(os.path.expanduser("~"), "Downloads", "Tuneget")
    os.makedirs(d, exist_ok=True)
    return d


class _Quiet:
    """Keep yt-dlp's own console noise out of the terminal; errors are reported by Tuneget."""
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def _base_opts():
    o = {"logger": _Quiet(), "quiet": True, "no_warnings": True, "noprogress": True, "retries": 5,
         "fragment_retries": 5, "ignoreerrors": False, "nocheckcertificate": False}
    if shutil.which("node"):
        o["js_runtimes"] = {"node": {}}
    if SETTINGS["cookies_file"]:
        o["cookiefile"] = SETTINGS["cookies_file"]
    if SETTINGS["cookies_browser"]:
        o["cookiesfrombrowser"] = (SETTINGS["cookies_browser"],)
    return o


def size_label(n):
    if not n:
        return "size unknown"
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.1f} {u}"
        n /= 1024


def split_links(text):
    """Links separated by spaces, commas or new lines."""
    import re as _re
    out = []
    for u in _re.split(r"[\s,]+", text or ""):
        if u and _re.fullmatch(r"[A-Za-z0-9_-]{11}", u) and not u.startswith("-"):
            u = "https://www.youtube.com/watch?v=" + u  # bare YouTube video id
        if u:
            out.append(u)
    return out


def preview(urls):
    """Look at several links at once (in parallel). One row per link: title, kind, item count, chapters."""
    from concurrent.futures import ThreadPoolExecutor
    def one(u):
        try:
            r = analyze(u)
            return {"url": u, "kind": r["kind"], "title": r["title"], "count": r["count"],
                    "duration": r.get("duration"), "chapters": r.get("chapters", []),
                    "entries": [e.get("title") for e in r.get("entries", [])][:5],
                    "items": r.get("entries", [])[:200], "thumbnail": r.get("thumbnail"), "uploader": r.get("uploader")}
        except Exception as e:
            return {"url": u, "error": str(e).replace("ERROR: ", "")[:300]}
    with ThreadPoolExecutor(max_workers=4) as ex:
        return list(ex.map(one, urls))


def analyze(url):
    """Look at a link without downloading: title, formats (res/fps/codec/size), chapters, subtitle languages."""
    if spotify.is_spotify(url):
        i = spotify.read(url)
        return {"kind": "spotify", "title": i["name"], "count": len(i["songs"]), "formats": [],
                "entries": [{"title": f"{t.artist} - {t.name}"} for t in i["songs"]][:200],
                "chapters": [], "subtitles": []}
    o = _base_opts()
    o.update(extract_flat="in_playlist", skip_download=True)
    with yt_dlp.YoutubeDL(o) as y:
        info = y.extract_info(url, download=False)
    if info.get("_type") == "playlist" or info.get("entries") is not None:
        es = [e for e in info["entries"] if e]
        th = info.get("thumbnail") or (info.get("thumbnails") or [{}])[-1].get("url")
        if not th and es:
            th = es[0].get("thumbnail") or ((es[0].get("thumbnails") or [{}])[-1].get("url"))
        if not th and es and es[0].get("id") and len(str(es[0]["id"])) == 11:
            th = "https://i.ytimg.com/vi/%s/hqdefault.jpg" % es[0]["id"]
        return {"kind": "playlist", "title": info.get("title") or "Playlist", "count": len(es), "formats": [],
                "thumbnail": th, "uploader": info.get("uploader") or info.get("channel"),
                "entries": [{"title": e.get("title") or e.get("id"), "duration": e.get("duration"),
                             "thumb": (((e.get("thumbnails") or [{}])[-1].get("url")) or ("https://i.ytimg.com/vi/%s/mqdefault.jpg" % e["id"] if len(str(e.get("id") or "")) == 11 else None))} for e in es][:300],
                "chapters": [], "subtitles": []}
    o.pop("extract_flat")
    with yt_dlp.YoutubeDL(o) as y:
        info = y.extract_info(url, download=False)
    fm = []
    for f in info.get("formats", []):
        if not f.get("format_id") or (f.get("vcodec") in (None, "none")):
            continue
        sz = f.get("filesize") or f.get("filesize_approx")
        fm.append({"id": str(f["format_id"]), "height": f.get("height"), "fps": f.get("fps"),
                   "vcodec": (f.get("vcodec") or "").split(".")[0], "acodec": (f.get("acodec") or "none").split(".")[0],
                   "size": sz, "label": f'{f.get("height")}p' + (f' {f["fps"]:g}fps' if f.get("fps") else "") +
                   f' · {(f.get("vcodec") or "").split(".")[0]} · {size_label(sz)}'})
    fm.sort(key=lambda f: (f["height"] or 0, f["fps"] or 0))
    subs = sorted(set(list((info.get("subtitles") or {}).keys()) + list((info.get("automatic_captions") or {}).keys())))
    return {"kind": "video", "title": info.get("title"), "duration": info.get("duration"), "count": 1,
            "uploader": info.get("uploader"), "thumbnail": info.get("thumbnail"), "formats": fm, "entries": [],
            "chapters": [{"title": c.get("title"), "start": c.get("start_time"), "end": c.get("end_time")}
                         for c in info.get("chapters") or []], "subtitles": subs[:60]}


def parse_import_list(text):
    res, urls = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        v = raw.strip()
        if not v or v.startswith("#"):
            continue
        if v.startswith(("http://", "https://")):
            urls.append(v)
            res.append({"line": n, "url": v, "status": "queued"})
        else:
            res.append({"line": n, "status": "invalid", "message": "Expected an http:// or https:// link"})
    return urls, res


def diagnostics():
    import subprocess
    d = {"yt_dlp": yt_dlp.version.__version__, "ffmpeg": bool(shutil.which("ffmpeg")), "node": bool(shutil.which("node")),
         "nvenc": False, "vaapi": False, "spotdl": None}
    if d["ffmpeg"]:
        try:
            t = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=10).stdout.lower()
            d["nvenc"] = "nvenc" in t and bool(shutil.which("nvidia-smi"))
            d["vaapi"] = "vaapi" in t and os.path.exists("/dev/dri")
        except Exception:
            pass
    try:
        import importlib.metadata as md
        d["spotdl"] = md.version("spotdl")
    except Exception:
        pass
    return d


def refresh_media_server(kind):
    """Ask Jellyfin/Plex to rescan. Env: JELLYFIN_URL + JELLYFIN_TOKEN, or PLEX_URL + PLEX_TOKEN."""
    import urllib.request
    kind = kind.lower()
    base = os.environ.get(kind.upper() + "_URL", "").rstrip("/")
    tok = os.environ.get(kind.upper() + "_TOKEN", "")
    if kind not in ("jellyfin", "plex"):
        raise ValueError("Unsupported media server")
    if not base or not tok:
        raise ValueError(f"Set {kind.upper()}_URL and {kind.upper()}_TOKEN")
    if kind == "jellyfin":
        req = urllib.request.Request(base + "/Library/Refresh", method="POST", headers={"X-Emby-Token": tok})
    else:
        req = urllib.request.Request(base + "/library/sections/all/refresh?X-Plex-Token=" + tok, method="GET")
    urllib.request.urlopen(req, timeout=15).read()
    return {"status": "refresh requested", "server": kind}


def clean(s):
    return re.sub(r'[\\/:*?"<>|]+', "_", s or "").strip(" .")[:120] or "untitled"


class Job:
    _ids = itertools.count(1)

    def __init__(self, url, title, mode, quality, afmt, bitrate, outdir, group=None, meta=None, opts=None):
        self.id = next(Job._ids)
        self.url, self.title, self.group = url, title, group
        self.mode, self.quality, self.afmt, self.bitrate = mode, quality, afmt, bitrate
        self.outdir, self.meta = outdir, meta
        self.state, self.pct, self.speed, self.eta = "queued", 0.0, 0, None
        self.started = self.finished = None
        self.size, self.error, self.file = 0, "", ""
        self.cancel = False
        self.paused = False
        self.opts = opts or {}  # format_id, subs, split_chapters, ratelimit_kbps, run_at

    def view(self):
        el = None
        if self.started:
            el = int((self.finished or time.time()) - self.started)
        return {"id": self.id, "title": self.title, "group": self.group, "state": self.state,
                "pct": round(self.pct, 1), "speed": self.speed, "eta": self.eta,
                "elapsed": el, "size": self.size, "error": self.error, "file": self.file,
                "mode": self.mode, "run_at": self.opts.get("run_at"), "format_id": self.opts.get("format_id")}


class Cancelled(Exception):
    pass


class Paused(Exception):
    pass


class Manager:
    def __init__(self, workers=3, store=None):
        self.store = store if store is not None else Store()
        self.jobs, self.lock, self.q = [], threading.Lock(), queue.Queue()
        self.ws = [threading.Thread(target=self._work, daemon=True) for _ in range(workers)]
        for w in self.ws:
            w.start()
        threading.Thread(target=self._scheduler, daemon=True).start()
        for spec in self.store.load_queue():  # restore unfinished queue from last session
            j = Job(spec["url"], spec["title"], spec["mode"], spec["quality"], spec["afmt"], spec["bitrate"],
                    spec["outdir"], group=spec.get("group"), opts=spec.get("opts"))
            if spec["url"] != "spotdl":
                self._enqueue(j)

    # ---- queue bookkeeping
    def _enqueue(self, j):
        with self.lock:
            self.jobs.append(j)
        if j.opts.get("run_at") and j.opts["run_at"] > time.time():
            j.state = "scheduled"
        else:
            self.q.put(j)
        self._persist()

    def _persist(self):
        with self.lock:
            specs = [(j.id, {"url": j.url, "title": j.title, "mode": j.mode, "quality": j.quality, "afmt": j.afmt,
                             "bitrate": j.bitrate, "outdir": j.outdir, "group": j.group, "opts": j.opts})
                     for j in self.jobs if j.state in ("queued", "scheduled", "paused", "downloading") and j.url != "spotdl"]
        self.store.save_queue(specs)

    def _scheduler(self):
        while True:
            time.sleep(1)
            now = time.time()
            with self.lock:
                due = [j for j in self.jobs if j.state == "scheduled" and j.opts.get("run_at", 0) <= now]
            for j in due:
                j.state = "queued"
                self.q.put(j)

    # ---- expanding links into jobs
    def add(self, urls, mode="video", quality="best", afmt="mp3", bitrate="192", outdir=None, **opts):
        """opts: format_id, subs (list of lang), split_chapters (bool), ratelimit_kbps, run_at (unix time)"""
        outdir = outdir or default_dir()
        os.makedirs(outdir, exist_ok=True)
        added, errors, skipped = [], [], []
        for url in [u.strip() for u in urls if u.strip()]:
            try:
                if SETTINGS["skip_known"] and not opts.get("force") and self.store.in_history(url):
                    skipped.append(url)
                    continue
                for j in self._expand(url, mode, quality, afmt, bitrate, outdir, opts):
                    self._enqueue(j)
                    added.append(j.id)
            except Exception as e:
                errors.append({"url": url, "error": re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")[:300]})
        return {"added": added, "errors": errors, "skipped": skipped}

    def _expand(self, url, mode, quality, afmt, bitrate, outdir, opts):
        if spotify.is_spotify(url):
            info = spotify.read(url, afmt, bitrate)
            multi = info["kind"] != "track"
            sub = os.path.join(outdir, clean(info["name"])) if multi else outdir
            out = [Job("spotdl", f"{t.artist} - {t.name}", "audio", quality, afmt, bitrate, sub,
                       group=("Spotify: " + info["name"]) if multi else None, meta=t, opts=opts) for t in info["songs"]]
            if not out:
                raise RuntimeError("No tracks found (private or unavailable Spotify link)")
            return out
        o = _base_opts()
        o.update(extract_flat="in_playlist", skip_download=True)
        with yt_dlp.YoutubeDL(o) as y:
            info = y.extract_info(url, download=False)
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            name = info.get("title") or "Playlist"
            sub = os.path.join(outdir, clean(name))
            out = []
            for i, e in enumerate([e for e in info["entries"] if e], 1):
                u = e.get("url") or e.get("webpage_url") or ""
                if not u.startswith("http"):
                    u = "https://www.youtube.com/watch?v=" + e["id"]
                out.append(Job(u, f'{i:02d}. {e.get("title") or e["id"]}', mode, quality, afmt, bitrate, sub,
                               group="Playlist: " + name, opts=opts))
            if not out:
                raise RuntimeError("Playlist is empty or private")
            return out
        return [Job(info.get("webpage_url") or url, info.get("title") or url, mode, quality, afmt, bitrate, outdir, opts=opts)]

    # ---- worker
    def _work(self):
        while True:
            j = self.q.get()
            if j.cancel or j.state in ("cancelled", "paused"):
                continue
            try:
                self._run(j)
            except Paused:
                j.state = "paused"
            except Cancelled:
                j.state = "cancelled"
            except Exception as e:
                j.state, j.error = "error", re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")[:300]
            j.finished = time.time()
            if j.state == "done":
                self.store.add_history(j.url if j.url != "spotdl" else f"spotify:{j.title}", j.title, j.file, j.mode, j.size)
                self._media_refresh()
            self._persist()

    def _media_refresh(self):
        for k in ("jellyfin", "plex"):
            if os.environ.get(k.upper() + "_URL") and not any(
                    x.state in ("queued", "downloading", "processing") for x in self.jobs):
                try:
                    refresh_media_server(k)
                except Exception:
                    pass

    def _opts(self, j):
        o = _base_opts()
        os.makedirs(j.outdir, exist_ok=True)
        o["outtmpl"] = os.path.join(j.outdir, "%(title)s.%(ext)s")
        o["noplaylist"] = True
        o["continuedl"] = True
        rl = j.opts.get("ratelimit_kbps") or SETTINGS["ratelimit"]
        if rl:
            o["ratelimit"] = int(rl) * 1024
        pps = []
        fid = j.opts.get("format_id")
        if j.mode == "audio":
            o["format"] = "bestaudio/best"
            if HAS_FFMPEG and j.afmt != "best":
                pp = {"key": "FFmpegExtractAudio", "preferredcodec": j.afmt}
                if j.afmt == "mp3":
                    pp["preferredquality"] = j.bitrate
                pps.append(pp)
        else:
            h = "" if j.quality == "best" else f"[height<={j.quality}]"
            if fid:
                o["format"] = f"{fid}+ba/{fid}/b" if HAS_FFMPEG else f"{fid}/b"
            else:
                o["format"] = f"bv*{h}+ba/b{h}/b" if HAS_FFMPEG else f"b{h}/b"
            if HAS_FFMPEG:
                o["merge_output_format"] = "mp4"
        if HAS_FFMPEG and SETTINGS["embed"]:
            pps.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": bool(SETTINGS["chapters"])})  # chapters shown in players (VLC, mpv, YouTube-style bars)
            if j.mode == "audio" and j.afmt in ("mp3", "m4a", "opus"):
                o["writethumbnail"] = True
                pps.append({"key": "EmbedThumbnail"})
        subs = j.opts.get("subs")
        if subs:
            o.update(writesubtitles=True, writeautomaticsub=True, subtitleslangs=list(subs))
            if HAS_FFMPEG and j.mode == "video":
                pps.append({"key": "FFmpegEmbedSubtitle"})
        if j.opts.get("split_chapters") and HAS_FFMPEG:
            pps.append({"key": "FFmpegSplitChapters", "force_keyframes": False})
            o["outtmpl"] = {"default": os.path.join(j.outdir, "%(title)s.%(ext)s"),
                            "chapter": os.path.join(j.outdir, "%(title)s - %(section_number)02d %(section_title)s.%(ext)s")}
        o["postprocessors"] = pps
        o["progress_hooks"] = [self._hook(j)]
        return o

    @staticmethod
    def _hook(j):
        def hook(d):
            if j.cancel:
                raise Cancelled()
            if j.paused:
                raise Paused()
            if d["status"] == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if tot:
                    j.pct = min(99.0, d.get("downloaded_bytes", 0) * 100.0 / tot)
                    j.size = tot
                j.speed, j.eta = d.get("speed") or 0, d.get("eta")
                j.state = "downloading"
            elif d["status"] == "finished":
                j.state, j.pct, j.eta = "processing", 99.0, 0
                j.file = d.get("filename", "")
        return hook

    def _run(self, j):
        j.started = j.started or time.time()
        j.state = "downloading"
        if j.url == "spotdl":
            j.hook = self._hook(j)
            j.file = spotify.download(j.meta, j, j.afmt if j.afmt != "best" else "mp3", j.bitrate, j.outdir)
            if os.path.exists(j.file):
                j.size = os.path.getsize(j.file)
            j.state, j.pct, j.eta = "done", 100.0, 0
            return
        with yt_dlp.YoutubeDL(self._opts(j)) as y:
            info = y.extract_info(j.url, download=True)
            if info and "entries" in info:
                info = info["entries"][0]
            if info:
                p = y.prepare_filename(info)
                if j.mode == "audio" and HAS_FFMPEG and j.afmt != "best":
                    p = os.path.splitext(p)[0] + "." + j.afmt
                elif j.mode == "video" and HAS_FFMPEG:
                    p = os.path.splitext(p)[0] + ".mp4"
                j.file = p
                if os.path.exists(p):
                    j.size = os.path.getsize(p)
        j.state, j.pct, j.eta = "done", 100.0, 0

    # ---- control
    def snapshot(self):
        with self.lock:
            return [j.view() for j in self.jobs]

    def _find(self, jid):
        return next((j for j in self.jobs if j.id == jid), None)

    def cancel(self, jid=None):
        with self.lock:
            for j in self.jobs:
                if (jid is None or j.id == jid) and j.state in ("queued", "scheduled", "paused", "downloading", "processing"):
                    j.cancel = True
                    if j.state != "downloading" and j.state != "processing":
                        j.state = "cancelled"
        self._persist()

    def pause(self, jid):
        j = self._find(jid)
        if j and j.url != "spotdl" and j.state in ("queued", "downloading"):
            j.paused = True
            if j.state == "queued":
                j.state = "paused"
        self._persist()

    def resume(self, jid):
        j = self._find(jid)
        if j and j.state == "paused":
            j.paused, j.state = False, "queued"
            self.q.put(j)
        self._persist()

    def retry(self, jid):
        j = self._find(jid)
        if j and j.state in ("error", "cancelled"):
            j.cancel, j.paused, j.state, j.pct, j.error = False, False, "queued", 0, ""
            self.q.put(j)
        self._persist()

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j.state in ("queued", "scheduled", "paused", "downloading", "processing")]
        self._persist()


def search_youtube(query, n=12):
    o = _base_opts()
    o.update(extract_flat=True, skip_download=True)
    with yt_dlp.YoutubeDL(o) as y:
        info = y.extract_info(f"ytsearch{n}:{query}", download=False)
    return [{"title": e.get("title"), "url": e.get("url") or "https://www.youtube.com/watch?v=" + e["id"],
             "duration": e.get("duration"), "channel": e.get("channel") or e.get("uploader")} for e in info.get("entries", []) if e]


class Subscriptions:
    """Follow a channel/playlist: check periodically, queue only videos newer than the last seen one."""
    def __init__(self, mgr):
        self.m, self.st = mgr, mgr.store
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, url, interval=3600, mode="video", quality="best", afmt="mp3"):
        o = _base_opts()
        o.update(extract_flat="in_playlist", skip_download=True, playlistend=1)
        with yt_dlp.YoutubeDL(o) as y:
            info = y.extract_info(url, download=False)
        ents = [e for e in info.get("entries") or [] if e]
        last = ents[0]["id"] if ents else None  # existing videos count as already seen
        self.st.q("INSERT OR REPLACE INTO subs(url,title,interval,last_id,last_check,spec) VALUES(?,?,?,?,?,?)",
                  (url, info.get("title") or url, max(60, int(interval)), last, time.time(),
                   json.dumps({"mode": mode, "quality": quality, "afmt": afmt})))
        return {"title": info.get("title"), "last_id": last}

    def list(self):
        return self.st.q("SELECT id,url,title,interval,last_id,last_check,paused FROM subs")

    def remove(self, sid):
        self.st.q("DELETE FROM subs WHERE id=?", (sid,))

    def check(self, row):
        o = _base_opts()
        o.update(extract_flat="in_playlist", skip_download=True, playlistend=30)
        with yt_dlp.YoutubeDL(o) as y:
            info = y.extract_info(row["url"], download=False)
        ids = [e["id"] for e in info.get("entries") or [] if e and e.get("id")]
        new = ids[:ids.index(row["last_id"])] if row["last_id"] in ids else (ids if row["last_id"] else [])
        spec = json.loads(row.get("spec") or "{}")
        if new:
            urls = ["https://www.youtube.com/watch?v=" + i for i in reversed(new)]
            self.m.add(urls, spec.get("mode", "video"), spec.get("quality", "best"), spec.get("afmt", "mp3"))
            self.st.q("UPDATE subs SET last_id=? WHERE id=?", (new[0], row["id"]))
        self.st.q("UPDATE subs SET last_check=? WHERE id=?", (time.time(), row["id"]))
        return new

    def _loop(self):
        while True:
            time.sleep(30)
            for r in self.st.q("SELECT * FROM subs WHERE paused=0"):
                if time.time() - (r["last_check"] or 0) >= r["interval"]:
                    try:
                        self.check(r)
                    except Exception:
                        self.st.q("UPDATE subs SET last_check=? WHERE id=?", (time.time(), r["id"]))
