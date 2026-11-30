"""Spotify tab, built on spotdl (MIT, https://github.com/spotdl/spotify-downloader).

Spotify audio is protected: spotdl reads the track list (title, artist, album,
cover) from Spotify, finds the matching audio on YouTube / YouTube Music and
downloads and tags it. spotdl is used as a library, not copied.
"""
import re, shutil, threading

_RE = re.compile(r"open\.spotify\.com/(?:intl-[a-z]+/)?(playlist|album|track|artist)/([A-Za-z0-9]+)")
_lock = threading.Lock()
_client = {}


def is_spotify(url):
    return bool(_RE.search(url))


def _get(fmt="mp3", bitrate="192"):
    from spotdl import Spotdl
    from spotdl.utils.config import DEFAULT_CONFIG
    key = (fmt, bitrate)
    with _lock:
        if key not in _client:
            from .core import SETTINGS
            a = []
            if shutil.which("node"):
                a.append("--js-runtimes node")
            # Same player-client fix as Tuneget+ itself (Rukn 1.1.12): android
            # first, then the default clients, so spotdl does not hit the
            # "confirm you're not a bot" check either.
            a.append("--extractor-args youtube:player_client=android,web")
            if SETTINGS["cookies_file"]:
                a.append('--cookies "%s"' % SETTINGS["cookies_file"])
            if SETTINGS["cookies_browser"]:
                a.append("--cookies-from-browser " + SETTINGS["cookies_browser"])
            args = " ".join(a) or None
            s = {"format": fmt, "bitrate": (bitrate + "k") if bitrate.isdigit() else "auto",
                 "audio_providers": ["youtube-music", "youtube"], "threads": 1,
                 "simple_tui": True, "overwrite": "skip"}
            if args:
                s["yt_dlp_args"] = args
            _client[key] = Spotdl(client_id=DEFAULT_CONFIG["client_id"],
                                  client_secret=DEFAULT_CONFIG["client_secret"],
                                  headless=True, downloader_settings=s)
        return _client[key]


def read(url, fmt="mp3", bitrate="192"):
    """-> {name, kind, songs:[spotdl Song]}"""
    sd = _get(fmt, bitrate)
    songs = sd.search([url])
    m = _RE.search(url)
    name = songs[0].list_name if songs and getattr(songs[0], "list_name", None) else \
        (songs[0].name if songs else "Spotify")
    return {"name": name, "kind": m.group(1) if m else "track", "songs": songs}


class _Tracker:
    """Receives spotdl's progress callbacks and forwards them to our Job."""
    def __init__(self, job):
        self.job = job

    def yt_dlp_progress_hook(self, d):
        self.job.hook(d)

    def ffmpeg_progress_hook(self, p):
        self.job.state = "processing"

    def set_path(self, p):
        self.job.file = str(p)

    def __getattr__(self, n):  # notify_* / update: not needed
        return lambda *a, **k: None


class _Handler:
    def __init__(self, job):
        self.job = job

    def get_new_tracker(self, song):
        return _Tracker(self.job)

    def __getattr__(self, n):
        return lambda *a, **k: None


def download(song, job, fmt, bitrate, outdir):
    sd = _get(fmt, bitrate)
    dl = sd.downloader
    old_out = dl.settings["output"]
    dl.settings["output"] = str(outdir) + "/{artists} - {title}.{output-ext}"
    with _lock:  # the shared downloader holds one progress handler at a time
        dl.progress_handler = _Handler(job)
        try:
            _, path = dl.search_and_download(song)
        finally:
            dl.settings["output"] = old_out
    if not path:
        raise RuntimeError("No match found or download failed (see log)")
    return str(path)
