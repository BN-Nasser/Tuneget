import os, re, shutil, subprocess, threading, time, queue, itertools
import yt_dlp, json, datetime
from . import __version__, spotify
from .store import Store

VIDEO_QUALITIES = ["best", "2160", "1440", "1080", "720", "480", "360", "240"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "best"]
AUDIO_BITRATES = ["320", "256", "192", "128"]
def _find_ffmpeg():
    """System ffmpeg first; for pip installs fall back to the bundled imageio-ffmpeg binary."""
    p = shutil.which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


FFMPEG_BIN = _find_ffmpeg()
HAS_FFMPEG = FFMPEG_BIN is not None
HAS_ARIA2C = shutil.which("aria2c") is not None
SB_API = "https://sponsor.ajay.app"
SB_DEFAULT_CATS = ["sponsor", "intro", "outro", "selfpromo", "interaction"]
SB_ALL_CATS = ["sponsor", "intro", "outro", "interaction", "selfpromo", "music_offtopic",
               "preview", "filler", "nonmusic", "poi_highlight", "poi_interaction", "hook",
               "event", "exclusive_access"]
# Player-client fallback chain, proven by Rukn 1.1.12: the default (web-family)
# clients get "Sign in to confirm you're not a bot" on many networks, while
# the android client still returns formats. None = yt-dlp's default clients.
CLIENT_CHAIN = ["android", "tv", "mweb", "ios", None]
LAST_GOOD = {"client": None}   # the player client that worked last, tried first next time


def client_chain():
    """Ordered player clients to try. A user list (Settings) wins; the last client that worked goes first."""
    user = SETTINGS.get("player_clients")
    if isinstance(user, str):
        user = [c.strip() for c in user.split(",") if c.strip()]
    chain = list(user) if user else list(CLIENT_CHAIN)
    if None not in chain and not user:
        chain.append(None)
    g = LAST_GOOD.get("client")
    if g is not None and g in chain:
        chain.remove(g)
        chain.insert(0, g)
    return chain


def _client_name(c):
    return c or "default"
NAME_TEMPLATES = {
    "title": "%(title)s.%(ext)s",
    "title_id": "%(title)s [%(id)s].%(ext)s",
    "uploader_title": "%(uploader)s - %(title)s.%(ext)s",
    "date_title": "%(upload_date)s - %(title)s.%(ext)s",
}
SETTINGS = {"cookies_file": None, "cookies_browser": None, "ratelimit": None, "embed": True, "outdir": None,
            "chapters": True, "skip_known": True,
            "sponsorblock": "off", "sb_cats": list(SB_DEFAULT_CATS),
            "downloader": "auto", "concurrent_fragments": 4, "container": "mp4",
            "format_sort": None, "sleep_interval": 1, "name_template": "%(title)s.%(ext)s",
            "write_meta": False, "load_aware": True,
            "proxy": None, "po_token": None, "player_clients": None, "impersonate": False,
            "ip_version": "auto", "source_address": None, "sleep_requests": 0,
            "download_archive": False, "live_from_start": False,
            "geo_bypass_country": None, "restrict_filenames": False, "set_mtime": True, "user_agent": None, "referer": None, "headers": None,
            "templates": {}}
_PERSISTENT_SETTINGS = ("cookies_file", "cookies_browser", "ratelimit", "embed", "outdir", "chapters",
                        "skip_known", "sponsorblock", "sb_cats", "downloader", "concurrent_fragments",
                        "container", "format_sort", "sleep_interval", "name_template", "write_meta",
                        "load_aware", "proxy", "po_token", "player_clients", "impersonate",
                        "ip_version", "source_address", "sleep_requests", "download_archive", "live_from_start", "geo_bypass_country", "restrict_filenames", "set_mtime", "user_agent", "referer",
                        "headers", "templates")


def default_dir():
    # A folder chosen in the app (main screen or Settings) wins and is remembered.
    custom = (SETTINGS.get("outdir") or "").strip()
    if custom:
        os.makedirs(custom, exist_ok=True)
        return custom
    # Inside a snap, $HOME points at the snap's private dir; SNAP_REAL_HOME is the
    # user's real home, so downloads land in the real Downloads folder.
    home = os.environ.get("SNAP_REAL_HOME") or os.path.expanduser("~")
    d = os.path.join(home, "Downloads", "Tuneget+")
    os.makedirs(d, exist_ok=True)
    return d


class _Quiet:
    """Keep yt-dlp's own console noise out of the terminal; errors are reported by Tuneget+."""
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def _is_botcheck(e):
    low = " ".join(str(e).lower().replace("error: ", "").split())
    return ("sign in" in low and "bot" in low) or "confirm you" in low or "not a bot" in low


def _is_transient(e):
    low = str(e).lower()
    for k in ("timed out", "timeout", "connection reset", "connection aborted", "network is unreachable",
              "temporary failure", "http error 429", "http error 500", "http error 502",
              "http error 503", "http error 504", "urlopen error", "name resolution", "resolve",
              "broken pipe", "remote end closed"):
        if k in low:
            return True
    return False


def botcheck_hint():
    """Ranked next steps for the YouTube bot check, based on what is already set up."""
    steps = []
    if not (SETTINGS.get("cookies_file") or SETTINGS.get("cookies_browser")):
        steps.append("1) Use your logged-in YouTube cookies: Settings > Cookies > pick your browser (or a cookies.txt file).")
    else:
        steps.append("1) Your cookies may be expired or from a logged-out browser: log in to YouTube again, then re-export or re-pick them.")
    steps.append("2) Update yt-dlp (Settings > Check now); YouTube changes often.")
    if not SETTINGS.get("po_token"):
        steps.append("3) Advanced: add a PO token (Settings > Advanced), or install the bgutil PO-token provider.")
    if not SETTINGS.get("proxy"):
        steps.append("4) If you are on a VPN or a data-centre network, switch to a home connection or set a proxy.")
    steps.append("5) Wait a few minutes: too many requests make it worse (raise the sleep between requests).")
    return "YouTube asked this computer to prove it is not a bot. Tuneget+ already tried several player clients. " + " ".join(steps)


def explain_error(e):
    """Plain-language cause + fix for every failure mode. Never a dead end."""
    m = " ".join(str(e).replace("ERROR: ", "").split())[:300]
    low = m.lower()
    if _is_botcheck(e):
        return m + " | FIX: " + botcheck_hint()
    if "private" in low:
        return m + " | FIX: this video or playlist is private. Sign in with cookies that can see it."
    if "unavailable" in low or "removed" in low or "deleted" in low:
        return m + " | FIX: YouTube removed this video, or it is not available in your country."
    if "age" in low and ("confirm" in low or "restricted" in low):
        return m + " | FIX: age-restricted video. Use --cookies-from-browser chrome while logged in to YouTube."
    if "requested format" in low or "format is not available" in low:
        return m + " | FIX: that exact format is gone. Retry without --format-id, or pick a lower quality."
    if "no match found" in low:
        return m + " | FIX: Spotify songs are fetched from YouTube, so the same bot check applies. " \
                   "Use cookies (see the bot-check tip), or try another track."
    if "ffmpeg" in low:
        return m + " | FIX: install ffmpeg (Windows: winget install ffmpeg, Ubuntu: sudo apt install ffmpeg)."
    if "aria2" in low:
        return m + " | FIX: aria2c is missing or failed. Install it (sudo apt install aria2), or use --downloader native."
    if "sponsorblock" in low:
        return m + " | FIX: the SponsorBlock service did not answer. Check your connection, or use --sponsorblock off."
    if _is_transient(e):
        return m + " | FIX: a network hiccup. Tuneget+ already retried; try again in a minute."
    if "urlopen" in low or "resolve" in low or "network" in low:
        return m + " | FIX: no internet connection, or a firewall is blocking YouTube."
    if "permission" in low or "denied" in low:
        return m + " | FIX: cannot write to the output folder. Pick another folder with -o."
    if "disk" in low or "no space" in low:
        return m + " | FIX: the disk is full. Free space or pick another output folder."
    return m


def _aria2c_version():
    if not HAS_ARIA2C:
        return ""
    try:
        out = subprocess.run(["aria2c", "--version"], capture_output=True, text=True, timeout=5).stdout
        return (out.splitlines() or [""])[0].strip()
    except Exception:
        return ""


def _backoff(n):
    """Retry wait in seconds: exponential (1,2,4,8...) capped at 30, plus random jitter."""
    import random
    return min(30.0, 2.0 ** n) + random.uniform(0, 1.0)


def _base_opts(client=None):
    o = {"logger": _Quiet(), "quiet": True, "no_warnings": True, "noprogress": True,
         "retries": 10, "fragment_retries": 10, "ignoreerrors": False, "nocheckcertificate": False,
         "socket_timeout": 30, "trim_file_name": 200,
         "retry_sleep_functions": {"http": _backoff, "fragment": _backoff, "file_access": _backoff, "extractor": _backoff},
         "extractor_retries": 5}
    if FFMPEG_BIN:
        o["ffmpeg_location"] = FFMPEG_BIN
    if SETTINGS.get("sleep_interval"):
        o["sleep_interval"] = SETTINGS["sleep_interval"]
        o["max_sleep_interval"] = max(5, int(SETTINGS["sleep_interval"]) * 5)
    yt_args = {}
    if client:
        yt_args["player_client"] = [client]
    if SETTINGS.get("po_token"):
        # "CLIENT.CONTEXT+TOKEN" (e.g. web.gvs+XXXX); several tokens separated by spaces or commas
        yt_args["po_token"] = [t for t in re.split(r"[\s,]+", str(SETTINGS["po_token"]).strip()) if t]
    if yt_args:
        o["extractor_args"] = {"youtube": yt_args}
    if SETTINGS.get("proxy"):
        o["proxy"] = SETTINGS["proxy"]
    ipv = str(SETTINGS.get("ip_version") or "auto")
    if SETTINGS.get("source_address"):
        o["source_address"] = SETTINGS["source_address"]
    elif ipv == "4":
        o["source_address"] = "0.0.0.0"
    elif ipv == "6":
        o["source_address"] = "::"
    if SETTINGS.get("sleep_requests"):
        o["sleep_interval_requests"] = float(SETTINGS["sleep_requests"])
    if SETTINGS.get("restrict_filenames"):
        o["restrictfilenames"] = True
    if SETTINGS.get("set_mtime") is False:
        o["updatetime"] = False   # file date = download time, not the video's upload date
    if SETTINGS.get("geo_bypass_country"):
        o["geo_bypass_country"] = str(SETTINGS["geo_bypass_country"]).strip().upper()[:2]
    hdrs = {}
    if isinstance(SETTINGS.get("headers"), dict):
        hdrs.update({str(k): str(v) for k, v in SETTINGS["headers"].items()})
    if SETTINGS.get("user_agent"):
        hdrs["User-Agent"] = str(SETTINGS["user_agent"])
    if SETTINGS.get("referer"):
        hdrs["Referer"] = str(SETTINGS["referer"])
    if hdrs:
        o["http_headers"] = hdrs
    if SETTINGS.get("download_archive"):
        from .store import data_dir
        o["download_archive"] = os.path.join(data_dir(), "archive.txt")   # yt-dlp skips ids listed here
    if SETTINGS.get("live_from_start"):
        o["live_from_start"] = True
    if SETTINGS.get("impersonate"):
        tgt = impersonate_target()
        if tgt is not None:
            o["impersonate"] = tgt
    if shutil.which("node"):
        o["js_runtimes"] = {"node": {}}
    if SETTINGS["cookies_file"]:
        o["cookiefile"] = SETTINGS["cookies_file"]
    if SETTINGS["cookies_browser"]:
        o["cookiesfrombrowser"] = (SETTINGS["cookies_browser"],)
    if os.name == "nt":
        o["windowsfilenames"] = True
    return o


def _pick_error(e1, e2):
    """Several client attempts failed: surface the most actionable error (bot-check wins)."""
    if _is_botcheck(e1) and not _is_botcheck(e2):
        return e1
    return e2


def _best_error(errors):
    best = errors[-1]
    for e in errors:
        if _is_botcheck(e):
            return e
    return best


def impersonate_target():
    """Browser-impersonation target when curl_cffi is installed, else None."""
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget
        return ImpersonateTarget("chrome")
    except Exception:
        return None


def _pause_between():
    import random
    time.sleep(random.uniform(0.4, 1.6))   # jitter so retries do not hit in lockstep


def _extract_with_fallback(url, base_opts):
    """extract_info() over the player-client chain. Returns (info, client_used)."""
    errors = []
    for client in client_chain():
        o = dict(base_opts)
        ea = dict(o.get("extractor_args") or {})
        yt = dict(ea.get("youtube") or {})
        yt.pop("player_client", None)
        if client:
            yt["player_client"] = [client]
        if yt:
            ea["youtube"] = yt
            o["extractor_args"] = ea
        else:
            o.pop("extractor_args", None)
        try:
            with yt_dlp.YoutubeDL(o) as y:
                info = y.extract_info(url, download=False)
            LAST_GOOD["client"] = client
            return info, _client_name(client)
        except Exception as e:
            errors.append(e)
            if len(errors) < len(client_chain()):
                _pause_between()
    raise _best_error(errors)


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
            entries = []
            for e in r.get("entries", [])[:200]:
                vid = e.get("id")
                url = e.get("url") or e.get("webpage_url") or e.get("ie_url")
                if url and not url.startswith("http") and vid:
                    url = "https://www.youtube.com/watch?v=" + vid
                if not url and vid:
                    url = "https://www.youtube.com/watch?v=" + vid
                th = e.get("thumbnail")
                if not th:
                    ths = e.get("thumbnails") or []
                    th = ths[-1].get("url") if ths else None
                if not th and vid:
                    th = f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"
                entries.append({"title": e.get("title"), "url": url, "id": vid,
                                "thumbnail": th, "duration": e.get("duration")})
            if r["kind"] == "video" and not entries:
                entries = [{"title": r["title"], "url": u, "id": None,
                            "thumbnail": r.get("thumbnail"), "duration": r.get("duration")}]
            return {"url": u, "kind": r["kind"], "title": r["title"], "count": r["count"],
                    "duration": r.get("duration"), "chapters": r.get("chapters", []),
                    "entries": entries,
                    "thumbnail": r.get("thumbnail") or (entries[0]["thumbnail"] if entries else None),
                    "uploader": r.get("uploader"),
                    "client": r.get("client")}
        except Exception as e:
            return {"url": u, "error": explain_error(e)}
    with ThreadPoolExecutor(max_workers=4) as ex:
        return list(ex.map(one, urls))


def analyze(url):
    """Look at a link without downloading: title, formats (res/fps/codec/size), chapters, subtitle languages."""
    if spotify.is_spotify(url):
        i = spotify.read(url)
        return {"kind": "spotify", "title": i["name"], "count": len(i["songs"]), "formats": [],
                "entries": [{"title": f"{t.artist} - {t.name}"} for t in i["songs"]][:200],
                "chapters": [], "subtitles": [], "client": "spotify"}
    o = _base_opts()
    o.update(extract_flat="in_playlist", skip_download=True)
    info, client = _extract_with_fallback(url, o)
    if info.get("_type") == "playlist" or info.get("entries") is not None:
        es = [e for e in info["entries"] if e]
        th = info.get("thumbnail") or (info.get("thumbnails") or [{}])[-1].get("url")
        if not th and es:
            th = es[0].get("thumbnail") or ((es[0].get("thumbnails") or [{}])[-1].get("url"))
        if not th and es and es[0].get("id") and len(str(es[0]["id"])) == 11:
            th = "https://i.ytimg.com/vi/%s/hqdefault.jpg" % es[0]["id"]
        return {"kind": "playlist", "title": info.get("title") or "Playlist", "count": len(es), "formats": [],
                "thumbnail": th, "uploader": info.get("uploader") or info.get("channel"), "client": client,
                "entries": [{"title": e.get("title") or e.get("id"), "duration": e.get("duration"),
                             "thumb": (((e.get("thumbnails") or [{}])[-1].get("url")) or ("https://i.ytimg.com/vi/%s/mqdefault.jpg" % e["id"] if len(str(e.get("id") or "")) == 11 else None))} for e in es][:300],
                "chapters": [], "subtitles": []}
    o.pop("extract_flat")
    info, client = _extract_with_fallback(url, o)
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
                         for c in info.get("chapters") or []], "subtitles": subs[:60], "client": client}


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


def parse_time(s):
    """'90' / '1:30' / '01:02:03' -> seconds (int)."""
    parts = [int(p) for p in str(s).strip().split(":")]
    if len(parts) > 3:
        raise ValueError("bad time %r" % s)
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


def parse_section(s):
    """'START-END' (times like 1:30 or 90) -> (start, end) seconds."""
    a, b = str(s).split("-", 1)
    start, end = parse_time(a), parse_time(b)
    if end <= start:
        raise ValueError("section end must be after start: %r" % s)
    return (start, end)


def match_entry(entry, opts):
    """Playlist filter: min/max duration (seconds) and title substring. Unknown values pass."""
    mn, mx = opts.get("min_duration"), opts.get("max_duration")
    dur = entry.get("duration")
    if dur is not None:
        if mn is not None and dur < mn:
            return False
        if mx is not None and dur > mx:
            return False
    tf = (opts.get("title_filter") or "").strip().lower()
    if tf and tf not in (entry.get("title") or "").lower():
        return False
    ud = _ymd(entry.get("upload_date"))
    if ud:   # flat playlist entries often have no date: unknown passes
        da, db = _ymd(opts.get("date_after")), _ymd(opts.get("date_before"))
        if da and ud < da:
            return False
        if db and ud > db:
            return False
    return True


def _ymd(v):
    """'2026-11-30' / '20261130' -> '20261130' (sortable), else None."""
    d = "".join(ch for ch in str(v or "") if ch.isdigit())
    return d if len(d) == 8 else None


def resolve_template(name):
    """Saved command template (a dict of yt-dlp options) by name, or None."""
    t = (SETTINGS.get("templates") or {}).get(name)
    return dict(t) if isinstance(t, dict) else None


def resolve_workers(spec):
    """'auto' picks 2-4 workers from the CPU count; anything else is clamped to 1-8."""
    if isinstance(spec, str) and spec.strip().lower() == "auto":
        try:
            n = os.cpu_count() or 2
        except Exception:
            n = 2
        return max(2, min(4, n))
    try:
        return max(1, min(8, int(spec)))
    except Exception:
        return 3


def sponsorblock_check(video_id):
    """Is the SponsorBlock API reachable, and how many segments does this video have?"""
    import hashlib, urllib.request, urllib.error
    h = hashlib.sha256(str(video_id).encode()).hexdigest()
    url = "%s/api/skipSegments/%s?videoID=%s&categories=%s" % (
        SB_API, h[:4], video_id, ",".join(SB_DEFAULT_CATS))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Tuneget+/" + __version__})
        with urllib.request.urlopen(req, timeout=5) as f:
            segs = json.loads(f.read().decode() or "[]")
        return {"reachable": True, "segments": len(segs)}
    except urllib.error.HTTPError:
        return {"reachable": True, "segments": 0}
    except Exception as e:
        return {"reachable": False, "segments": 0, "error": str(e)[:120]}


def _vt(v):
    out = []
    for p in str(v).lstrip("vV").split("."):
        d = "".join(ch for ch in p if ch.isdigit())
        out.append(int(d or 0))
    return tuple(out)


def ytdlp_latest():
    """Latest yt-dlp release on PyPI (best effort, None when offline)."""
    import urllib.request
    with urllib.request.urlopen(
            urllib.request.Request("https://pypi.org/pypi/yt-dlp/json", headers={"User-Agent": "Tuneget+/" + __version__}),
            timeout=5) as f:
        return json.loads(f.read().decode())["info"]["version"]


def update_ytdlp():
    """Upgrade the yt-dlp library with pip (pip installs only). Frozen builds must use a new Tuneget+ release."""
    import sys
    if getattr(sys, "frozen", False) or getattr(sys, "_MEIPASS", None):
        return {"ok": False, "reason": "bundled",
                "message": "yt-dlp is bundled inside this build. Install a new Tuneget+ release to get a newer yt-dlp."}
    try:
        import importlib.metadata as md
        cur = md.version("yt-dlp")
    except Exception:
        cur = yt_dlp.version.__version__
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
                           capture_output=True, text=True, timeout=300)
        try:
            import importlib.metadata as md
            new = md.version("yt-dlp")
        except Exception:
            new = cur
        if r.returncode == 0:
            return {"ok": True, "from": cur, "to": new,
                    "message": "yt-dlp updated %s -> %s. Restart Tuneget+ to use it." % (cur, new)}
        tail = (r.stderr or r.stdout or "pip failed").strip().splitlines()[-1][:200]
        return {"ok": False, "reason": "pip", "message": "pip failed: " + tail}
    except Exception as e:
        return {"ok": False, "reason": "error", "message": str(e)[:200]}


def _po_provider():
    try:
        import importlib.util as u
        return bool(u.find_spec("bgutil_ytdlp_pot_provider"))
    except Exception:
        return False


def diagnostics():
    d = {"yt_dlp": yt_dlp.version.__version__, "ffmpeg": bool(FFMPEG_BIN), "node": bool(shutil.which("node")),
         "nvenc": False, "vaapi": False, "spotdl": None,
         "aria2c": HAS_ARIA2C, "aria2c_version": _aria2c_version(),
         "sponsorblock": False, "player_clients": [_client_name(c) for c in client_chain()],
         "impersonation": impersonate_target() is not None, "po_provider": _po_provider(),
         "last_good_client": _client_name(LAST_GOOD["client"]) if LAST_GOOD["client"] else None,
         "ytdlp_latest": None, "ytdlp_update": False}
    if d["ffmpeg"]:
        try:
            t = subprocess.run([FFMPEG_BIN or "ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=10).stdout.lower()
            d["nvenc"] = "nvenc" in t and bool(shutil.which("nvidia-smi"))
            d["vaapi"] = "vaapi" in t and os.path.exists("/dev/dri")
        except Exception:
            pass
    try:
        import importlib.metadata as md
        d["spotdl"] = md.version("spotdl")
    except Exception:
        pass
    try:
        d["sponsorblock"] = sponsorblock_check("jNQXAC9IVRw")["reachable"]
    except Exception:
        pass
    try:
        latest = ytdlp_latest()
        d["ytdlp_latest"] = latest
        d["ytdlp_update"] = _vt(latest) > _vt(d["yt_dlp"])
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


def load_settings(store):
    """Read persisted settings (SQLite) into SETTINGS. Missing keys keep their defaults."""
    try:
        for row in store.q("SELECT key, value FROM settings"):
            k = row["key"]
            if k not in _PERSISTENT_SETTINGS:
                continue
            try:
                SETTINGS[k] = json.loads(row["value"])
            except Exception:
                SETTINGS[k] = row["value"]
    except Exception:
        pass


def save_settings(store):
    """Write the persistent subset of SETTINGS to SQLite."""
    for k in _PERSISTENT_SETTINGS:
        try:
            store.set_setting(k, json.dumps(SETTINGS.get(k)))
        except Exception:
            pass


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
        self.attempts = 0      # download attempts (each run over the client chain)
        self.client = ""       # player client that finally worked: android / default
        self.opts = opts or {}  # format_id, subs, split_chapters, ratelimit_kbps, run_at, ...

    def view(self):
        el = None
        if self.started:
            el = int((self.finished or time.time()) - self.started)
        return {"id": self.id, "title": self.title, "group": self.group, "state": self.state,
                "pct": round(self.pct, 1), "speed": self.speed, "eta": self.eta,
                "elapsed": el, "size": self.size, "error": self.error, "file": self.file,
                "mode": self.mode, "run_at": self.opts.get("run_at"), "format_id": self.opts.get("format_id"),
                "attempts": self.attempts, "client": self.client}


class Cancelled(Exception):
    pass


class Paused(Exception):
    pass


class Manager:
    def __init__(self, workers=3, store=None):
        self.store = store if store is not None else Store()
        self.workers = resolve_workers(workers)
        self.jobs, self.lock, self.q = [], threading.Lock(), queue.Queue()
        self.ws = [threading.Thread(target=self._work, daemon=True) for _ in range(self.workers)]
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
        """opts: format_id, subs (list of lang), split_chapters (bool), ratelimit_kbps, run_at (unix time),
        playlist_items, min_duration, max_duration, title_filter, sections, video_password, username,
        password, extra_args (dict), fps, format_sort, container, sponsorblock, sb_cats, downloader,
        concurrent_fragments, write_meta, name_template"""
        outdir = outdir or default_dir()
        os.makedirs(outdir, exist_ok=True)
        opts = dict(opts)
        if opts.get("template"):
            tpl = resolve_template(opts["template"])
            if tpl is None:
                return {"added": [], "skipped": [], "filtered": 0,
                        "errors": [{"url": "", "error": "No saved template named %r. | FIX: save it first (Advanced > Templates)." % opts["template"]}]}
            merged = dict(tpl)
            merged.update(opts.get("extra_args") or {})   # what you typed now wins over the template
            opts["extra_args"] = merged
        added, errors, skipped, filtered = [], [], [], 0
        for url in [u.strip() for u in urls if u.strip()]:
            try:
                if SETTINGS["skip_known"] and not opts.get("force") and self.store.in_history(url):
                    skipped.append(url)
                    continue
                jobs, n_filtered = self._expand(url, mode, quality, afmt, bitrate, outdir, opts)
                filtered += n_filtered
                for j in jobs:
                    self._enqueue(j)
                    added.append(j.id)
            except Exception as e:
                errors.append({"url": url, "error": explain_error(e)})
        return {"added": added, "errors": errors, "skipped": skipped, "filtered": filtered}

    def _expand(self, url, mode, quality, afmt, bitrate, outdir, opts):
        if spotify.is_spotify(url):
            info = spotify.read(url, afmt, bitrate)
            multi = info["kind"] != "track"
            sub = os.path.join(outdir, clean(info["name"])) if multi else outdir
            out = [Job("spotdl", f"{t.artist} - {t.name}", "audio", quality, afmt, bitrate, sub,
                       group=("Spotify: " + info["name"]) if multi else None, meta=t, opts=opts) for t in info["songs"]]
            if not out:
                raise RuntimeError("No tracks found (private or unavailable Spotify link)")
            return out, 0
        o = _base_opts()
        o.update(extract_flat="in_playlist", skip_download=True)
        if opts.get("playlist_items"):
            o["playlist_items"] = opts["playlist_items"]
        info, _client = _extract_with_fallback(url, o)
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            name = info.get("title") or "Playlist"
            sub = os.path.join(outdir, clean(name))
            out, filtered = [], 0
            cap = int(opts.get("max_downloads") or 0)
            for i, e in enumerate([e for e in info["entries"] if e], 1):
                u = e.get("url") or e.get("webpage_url") or ""
                if not u.startswith("http"):
                    u = "https://www.youtube.com/watch?v=" + e["id"]
                if opts.get("break_on_existing") and self.store.in_history(u):
                    break   # newest-first playlists: stop at the first one you already have
                if not match_entry(e, opts):
                    filtered += 1
                    continue
                if cap and len(out) >= cap:
                    break
                out.append(Job(u, f'{i:02d}. {e.get("title") or e["id"]}', mode, quality, afmt, bitrate, sub,
                               group="Playlist: " + name, opts=opts))
            if not out:
                raise RuntimeError("Playlist is empty, private, or everything was filtered out")
            return out, filtered
        return [Job(info.get("webpage_url") or url, info.get("title") or url, mode, quality, afmt, bitrate, outdir, opts=opts)], 0

    # ---- worker
    def _wait_for_capacity(self):
        """Smart queueing (Open Video Downloader idea): when the machine is already
        busy, wait a little before starting another download instead of piling on."""
        if not SETTINGS.get("load_aware") or not hasattr(os, "getloadavg"):
            return
        try:
            ncpu = os.cpu_count() or 1
        except Exception:
            return
        waited = 0
        while waited < 60:
            try:
                if os.getloadavg()[0] <= ncpu:
                    return
            except Exception:
                return
            time.sleep(5)
            waited += 5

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
                # Transient network hiccup: retry automatically once more, no dead end.
                if _is_transient(e) and j.attempts < 3:
                    j.attempts += 1
                    j.state = "queued"
                    j.error = ""
                    threading.Timer(10, lambda jj=j: self.q.put(jj)).start()
                    self._persist()
                    continue
                j.state, j.error = "error", explain_error(e)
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

    def _outtmpl(self, outdir, chapter=False):
        tpl = SETTINGS.get("name_template") or "%(title)s.%(ext)s"
        if "%(ext)s" not in tpl:
            tpl += ".%(ext)s"
        if chapter and "%(title)s" in tpl:
            tpl = tpl.replace("%(title)s", "%(title)s - %(section_number)02d %(section_title)s", 1)
        return os.path.join(outdir, tpl)

    def _opts(self, j, client=None):
        o = _base_opts(client)
        os.makedirs(j.outdir, exist_ok=True)
        o["outtmpl"] = self._outtmpl(j.outdir)
        o["noplaylist"] = True
        o["continuedl"] = True
        o["nooverwrites"] = False
        rl = j.opts.get("ratelimit_kbps") or SETTINGS["ratelimit"]
        if rl:
            o["ratelimit"] = int(rl) * 1024
        # Downloader: aria2c when available (Seal's headline feature), else native fragments.
        dl = j.opts.get("downloader") or SETTINGS.get("downloader") or "auto"
        if dl == "aria2c" or (dl == "auto" and HAS_ARIA2C):
            o["downloader"] = "aria2c"
            o["downloader_args"] = {"aria2c": ["-x", "16", "-s", "16", "-k", "1M"]}
        else:
            o["concurrent_fragments"] = int(j.opts.get("concurrent_fragments") or SETTINGS.get("concurrent_fragments") or 4)
        # SponsorBlock: mark chapters, cut the segments out, or mark them as chapters.
        sb = j.opts.get("sponsorblock") or SETTINGS.get("sponsorblock") or "off"
        cats = j.opts.get("sb_cats") or SETTINGS.get("sb_cats") or SB_DEFAULT_CATS
        if isinstance(cats, str):
            cats = [c.strip() for c in cats.split(",") if c.strip()]
        cats = [c for c in cats if c in SB_ALL_CATS] or list(SB_DEFAULT_CATS)
        # NOTE: yt-dlp's Python API ignores sponsorblock_* params (only its CLI parser turns them into
        # postprocessors), so build the postprocessors ourselves.
        sb_pps = []
        rm_patterns = [x.strip() for x in str(j.opts.get("remove_chapters") or "").split(",") if x.strip()] \
            if not isinstance(j.opts.get("remove_chapters"), list) else list(j.opts["remove_chapters"])
        if HAS_FFMPEG and (sb != "off" or rm_patterns):
            if sb != "off":
                sb_pps.append({"key": "SponsorBlock", "categories": set(cats), "api": SB_API, "when": "after_filter"})
            sb_pps.append({"key": "ModifyChapters", "remove_chapters_patterns": rm_patterns,
                           "remove_sponsor_segments": set(cats) if sb == "remove" else set(),
                           "remove_ranges": [], "sponsorblock_chapter_title": "[SponsorBlock]: %(category_names)l",
                           "force_keyframes": False})
        # Container (remux) and format preferences (Open Video Downloader parity).
        container = j.opts.get("container") or SETTINGS.get("container") or "mp4"
        fs = j.opts.get("format_sort") or SETTINGS.get("format_sort")
        if fs:
            o["format_sort"] = [f.strip() for f in str(fs).split(",") if f.strip()]
        fps = j.opts.get("fps")
        fps_s = f"[fps<={int(fps)}]" if fps else ""
        pps = []
        fid = j.opts.get("format_id")
        if j.mode == "audio":
            o["format"] = "bestaudio/best"
            if HAS_FFMPEG and j.afmt != "best":
                pp = {"key": "FFmpegExtractAudio", "preferredcodec": j.afmt}
                if j.afmt in ("mp3", "m4a", "opus"):
                    pp["preferredquality"] = j.bitrate
                pps.append(pp)
        else:
            h = "" if j.quality == "best" else f"[height<={j.quality}]"
            if fid:
                o["format"] = f"{fid}+ba/{fid}/b" if HAS_FFMPEG else f"{fid}/b"
            else:
                o["format"] = f"bv*{h}{fps_s}+ba/b{h}{fps_s}/b" if HAS_FFMPEG else f"b{h}{fps_s}/b"
            if HAS_FFMPEG:
                o["merge_output_format"] = container
        # Batch B: remux/recode, audio quality for every codec, subtitle options
        rv = j.opts.get("recode_video")
        if HAS_FFMPEG and j.mode == "video" and rv in ("mp4", "mkv", "webm", "avi", "mov", "flv"):
            pps.append({"key": "FFmpegVideoConvertor", "preferedformat": rv})
        rm = j.opts.get("remux_video")
        if HAS_FFMPEG and j.mode == "video" and not rv and rm in ("mp4", "mkv", "webm", "avi", "mov", "flv"):
            pps.append({"key": "FFmpegVideoRemuxer", "preferedformat": rm})
        pps.extend(sb_pps)
        if HAS_FFMPEG and SETTINGS["embed"]:
            pps.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": bool(SETTINGS["chapters"])})
            if j.mode == "audio" and j.afmt in ("mp3", "m4a", "opus"):
                o["writethumbnail"] = True
                pps.append({"key": "EmbedThumbnail"})
        subs = j.opts.get("subs")
        if subs:
            o.update(writesubtitles=True, writeautomaticsub=j.opts.get("sub_auto") is not False, subtitleslangs=list(subs))
            sf = j.opts.get("sub_format")
            if HAS_FFMPEG and sf in ("srt", "vtt", "ass", "lrc"):
                pps.append({"key": "FFmpegSubtitlesConvertor", "format": sf})
            if HAS_FFMPEG and j.mode == "video":
                pps.append({"key": "FFmpegEmbedSubtitle"})
        if j.opts.get("split_chapters") and HAS_FFMPEG:
            pps.append({"key": "FFmpegSplitChapters", "force_keyframes": False})
            o["outtmpl"] = {"default": self._outtmpl(j.outdir),
                            "chapter": self._outtmpl(j.outdir, chapter=True)}
        if j.opts.get("sections"):
            from yt_dlp.utils import download_range_func
            ranges = []
            for s in j.opts["sections"]:
                try:
                    ranges.append(parse_section(s))
                except Exception:
                    pass
            if ranges:
                o["download_ranges"] = download_range_func(None, ranges)
                o["force_keyframes_at_cuts"] = False
        if j.opts.get("write_meta") or SETTINGS.get("write_meta"):
            o["writeinfojson"] = True
            o["writedescription"] = True
            o["writethumbnail"] = True
        if j.opts.get("video_password"):
            o["videopassword"] = j.opts["video_password"]
        if j.opts.get("username"):
            o["username"] = j.opts["username"]
        if j.opts.get("password"):
            o["password"] = j.opts["password"]
        if j.opts.get("netrc"):
            o["usenetrc"] = True
        if j.opts.get("twofactor"):
            o["twofactor"] = str(j.opts["twofactor"])
        try:
            wv = int(j.opts.get("wait_for_video") or 0)
        except (TypeError, ValueError):
            wv = 0
        if wv > 0:   # wait for a scheduled premiere/live to start: poll every 30s up to wv minutes
            o["wait_for_video"] = (30, max(30, wv * 60))
        # Skip videos by view count / age rating (yt-dlp match filter, built from numbers only).
        conds = []
        for key, field, op in (("min_views", "view_count", ">="), ("max_age_limit", "age_limit", "<=")):
            try:
                n = int(j.opts.get(key) or 0)
            except (TypeError, ValueError):
                n = 0
            if n > 0:
                conds.append("%s %s %d" % (field, op, n))
        if conds:
            from yt_dlp.utils import match_filter_func
            o["match_filter"] = match_filter_func(" & ".join(conds))
        # Power users: any other yt-dlp option as JSON (Seal's custom-command idea).
        extra = dict(j.opts.get("extra_args") or {})
        if isinstance(extra, dict):
            for k in ("progress_hooks", "logger", "outtmpl", "quiet", "no_warnings", "noprogress",
                      "extractor_args", "cookiefile", "cookiesfrombrowser"):
                extra.pop(k, None)
            o.update(extra)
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
        self._wait_for_capacity()
        j.started = j.started or time.time()
        j.state = "downloading"
        if j.url == "spotdl":
            j.hook = self._hook(j)
            j.file = spotify.download(j.meta, j, j.afmt if j.afmt != "best" else "mp3", j.bitrate, j.outdir)
            if os.path.exists(j.file):
                j.size = os.path.getsize(j.file)
            j.state, j.pct, j.eta, j.client = "done", 100.0, 0, "spotify"
            return
        j.attempts += 1
        errors = []
        chain = client_chain()
        for client in chain:
            try:
                with yt_dlp.YoutubeDL(self._opts(j, client)) as y:
                    info = y.extract_info(j.url, download=True)
                    if info and "entries" in info:
                        info = info["entries"][0]
                    if info:
                        p = y.prepare_filename(info)
                        container = j.opts.get("container") or SETTINGS.get("container") or "mp4"
                        if j.mode == "audio" and HAS_FFMPEG and j.afmt != "best":
                            p = os.path.splitext(p)[0] + "." + j.afmt
                        elif j.mode == "video" and HAS_FFMPEG:
                            p = os.path.splitext(p)[0] + "." + container
                        j.file = p
                        if os.path.exists(p):
                            j.size = os.path.getsize(p)
                j.state, j.pct, j.eta, j.client = "done", 100.0, 0, _client_name(client)
                LAST_GOOD["client"] = client
                return
            except (Cancelled, Paused):
                raise
            except Exception as e:
                errors.append(e)
                if len(errors) < len(chain):
                    _pause_between()
        raise _best_error(errors)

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
            j.attempts = 0
            self.q.put(j)
        self._persist()

    def retry_failed(self):
        n = 0
        for j in list(self.jobs):
            if j.state == "error":
                j.cancel, j.paused, j.state, j.pct, j.error = False, False, "queued", 0, ""
                j.attempts = 0
                self.q.put(j)
                n += 1
        self._persist()
        return n

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j.state in ("queued", "scheduled", "paused", "downloading", "processing")]
        self._persist()


def search_youtube(query, n=12):
    o = _base_opts()
    o.update(extract_flat=True, skip_download=True)
    info, _client = _extract_with_fallback(f"ytsearch{n}:{query}", o)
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
        info, _client = _extract_with_fallback(url, o)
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
        info, _client = _extract_with_fallback(row["url"], o)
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
