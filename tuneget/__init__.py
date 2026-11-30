APP_NAME = "Tuneget+"   # single place to change the product name
__version__ = "1.0.6"

try:
    from . import ytdlp_live as _yl
    LIVE_YTDLP = _yl.bootstrap()   # must run before anything imports yt_dlp
except Exception:
    LIVE_YTDLP = None
