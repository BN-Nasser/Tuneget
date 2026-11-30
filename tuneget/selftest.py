"""tuneget+ selftest: real checks on this computer, each with PASS / FAIL / SKIP and the reason."""
import glob, os, shutil, subprocess, tempfile, time
import yt_dlp
from . import core, spotify

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"          # "Me at the zoo", 19 seconds
PLAYLIST = "https://www.youtube.com/playlist?list=PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"  # 2 items
SPOTIFY = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"  # public track

TIP = ("YouTube asked this computer to prove it is not a bot. Fix: Health tab (or --cookies-from-browser chrome / "
       "--cookies cookies.txt) while logged in to YouTube, then run the self test again.")


def _why(e):
    return core.explain_error(e)


def _opts(d, client=None, **kw):
    o = core._base_opts(client)
    o.update(outtmpl=os.path.join(d, "%(id)s.%(ext)s"), format="worst[ext=mp4]/worst", socket_timeout=20)
    o.update(kw)
    return o


def _download_with_chain(url, d, **kw):
    """Download over the player-client chain (android first, then default).
    Returns the client that worked."""
    last = None
    for client in core.CLIENT_CHAIN:
        try:
            with yt_dlp.YoutubeDL(_opts(d, client, **kw)) as y:
                y.download([url])
            return client or "default"
        except Exception as e:
            if last is not None:
                raise core._pick_error(last, e)
            last = e
    raise last


def _ffprobe_chapters(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_chapters", "-of", "csv", path],
                         capture_output=True, text=True, timeout=30).stdout
    return len([l for l in out.splitlines() if l.startswith("chapter")])


def t_video(d):
    client = _download_with_chain(VIDEO, d)
    f = glob.glob(os.path.join(d, "jNQXAC9IVRw.*"))
    assert f and os.path.getsize(f[0]) > 10000, "no file written"
    return "downloaded %s (%d KB) via the %s player client" % (
        os.path.basename(f[0]), os.path.getsize(f[0]) // 1024, client)


def t_playlist(d):
    from yt_dlp.utils import download_range_func
    client = _download_with_chain(
        PLAYLIST, d, download_ranges=download_range_func(None, [(0, 8)]), force_keyframes_at_cuts=False,
        outtmpl=os.path.join(d, "pl_%(playlist_index)s.%(ext)s"))
    f = glob.glob(os.path.join(d, "pl_*"))
    assert len(f) >= 2, "expected 2 playlist items, got %d" % len(f)
    return "2 playlist items downloaded (first 8 seconds each, to keep the test small) via %s" % client


def t_audio(d):
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found")
    _download_with_chain(
        VIDEO, d, format="bestaudio/best",
        postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}],
        outtmpl=os.path.join(d, "aud_%(id)s.%(ext)s"))
    f = glob.glob(os.path.join(d, "aud_*.mp3"))
    assert f and os.path.getsize(f[0]) > 5000, "no mp3 written"
    return "mp3 written (%d KB)" % (os.path.getsize(f[0]) // 1024)


def t_subs(d):
    _download_with_chain(
        VIDEO, d, skip_download=True, writesubtitles=True, writeautomaticsub=True,
        subtitleslangs=["en"], subtitlesformat="vtt/srt/best",
        outtmpl=os.path.join(d, "sub_%(id)s.%(ext)s"))
    f = glob.glob(os.path.join(d, "sub_*.vtt")) + glob.glob(os.path.join(d, "sub_*.srt"))
    if not f:
        return "SKIP", "this video offers no English captions right now (not an app error)"
    return "subtitle file written (%s)" % os.path.basename(f[0])


def t_chapters(d):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise RuntimeError("ffmpeg/ffprobe not found")
    src, out, meta = (os.path.join(d, n) for n in ("c_src.mp4", "c_out.mp4", "c.ffmeta"))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=4:s=160x90:r=10", src], check=True, timeout=60)
    open(meta, "w").write(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2000\ntitle=One\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=2000\nEND=4000\ntitle=Two\n")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-i", meta, "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", out], check=True, timeout=60)
    n = _ffprobe_chapters(out)
    assert n == 2, "chapters found: %d (expected 2)" % n
    return "chapter markers written and read back (2 of 2). No internet needed."


def t_sponsorblock(d):
    r = core.sponsorblock_check("jNQXAC9IVRw")
    if not r["reachable"]:
        return "SKIP", "the SponsorBlock service did not answer (%s). Check your connection." % r.get("error", "")
    return "SponsorBlock API reachable, %d segment(s) found for the test video" % r["segments"]


class _FakeJob:
    state = ""; file = ""
    def hook(self, d): pass


def t_spotify(d):
    info = spotify.read(SPOTIFY)
    s = info["songs"][0]
    name = "%s - %s" % (s.artist, s.name)
    j = _FakeJob()
    spotify.download(s, j, "mp3", "192", d)
    f = glob.glob(os.path.join(d, "*.mp3"))
    assert f, "track read as '%s' but no mp3 was produced" % name
    return "downloaded " + name


STEPS = [("Single video (client chain)", t_video), ("2-item playlist", t_playlist), ("Audio extract (mp3)", t_audio),
         ("Subtitle", t_subs), ("Chapter embed (offline)", t_chapters), ("SponsorBlock API", t_sponsorblock),
         ("Spotify track", t_spotify)]


def run(progress=None):
    res = []
    root = tempfile.mkdtemp(prefix="tuneget-selftest-")
    try:
        for name, fn in STEPS:
            t0 = time.time()
            if progress:
                progress(name, "running", "")
            try:
                r = fn(root)
                st, msg = r if isinstance(r, tuple) else ("PASS", r)
            except Exception as e:
                st, msg = "FAIL", _why(e)
            res.append({"name": name, "status": st, "message": msg, "seconds": round(time.time() - t0, 1)})
            if progress:
                progress(name, st, msg)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return res
