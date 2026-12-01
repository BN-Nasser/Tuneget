import argparse, json, os, re, sys, time, datetime
from . import APP_NAME, __version__, core

# ---------- colours (off when piped, or when NO_COLOR is set) ----------
if os.name == "nt":
    os.system("")  # turns on ANSI colours in the Windows terminal
USE_C = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def c(txt, code):
    return "\x1b[%sm%s\x1b[0m" % (code, txt) if USE_C else str(txt)


def bold(t): return c(t, "1")
def dim(t): return c(t, "2")
def red(t): return c(t, "31")
def green(t): return c(t, "32")
def yellow(t): return c(t, "33")
def violet(t): return c(t, "38;5;141")
def cyan(t): return c(t, "36")


def fmt_t(s):
    if s is None: return "--:--"
    s = int(s)
    return "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60) if s >= 3600 else "%02d:%02d" % (s // 60, s % 60)


def fmt_b(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%.0f %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024


def bar(p, w=22):
    f = int(w * max(0, min(100, p)) / 100)
    return violet("█" * f) + dim("░" * (w - f))


def err(msg):
    print(red("✗ ") + msg, file=sys.stderr)


COMMANDS = [
    ("get URL [URL...]", "download videos, playlists or Spotify links (several at once)"),
    ("preview URL [URL...]", "look first: title, video/playlist, item count, chapters"),
    ("info URL", "exact formats (resolution, fps, codec, size), chapters, subtitles"),
    ("search WORDS", "search YouTube and print links"),
    ("import FILE", "download every link in a text file (# lines ignored)"),
    ("history [--clear]", "list or clear downloaded items"),
    ("subs add|list|remove|check|watch", "follow a channel or playlist, grab new videos"),
    ("selftest", "run real checks on this computer: PASS/FAIL with reasons"),
    ("health", "check ffmpeg, yt-dlp, node, spotdl, aria2c, SponsorBlock, GPU encoders"),
    ("ytdlp-update", "update yt-dlp now (also automatic by default)"),
    ("template", "saved command templates (list / save / delete)"),
    ("media-refresh jellyfin|plex", "ask your media server to rescan"),
    ("ui", "open the graphical interface in your browser"),
]


def print_menu():
    print()
    print(violet("  ♪  ") + bold(APP_NAME) + " " + dim(__version__))
    print(dim("  Download YouTube videos and playlists, and Spotify playlists, from the terminal."))
    print(bold("\n  Commands"))
    for a, b in COMMANDS:
        print("    " + cyan(("tuneget+ " + a).ljust(42)) + " " + b)
    print(bold("\n  Examples"))
    for e in ("tuneget+ get https://youtube.com/playlist?list=... -a -f mp3 -b 320",
              "tuneget+ get LINK1 LINK2 LINK3 -q 1080 --subs en --limit 2000",
              "tuneget+ get https://open.spotify.com/playlist/...",
              "tuneget+ get LINK --sponsorblock remove --downloader aria2c --container mkv",
              "tuneget+ preview LINK1 LINK2",
              'tuneget+ get LINK --at "2026-12-01 03:00"     (waits in this window)'):
        print("    " + dim(e))
    print(dim("\n  Help for any command: tuneget+ <command> --help\n"))


def parse_when(s):
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%H:%M"):
        try:
            d = datetime.datetime.strptime(s, f)
            if f == "%H:%M":
                n = datetime.datetime.now()
                d = n.replace(hour=d.hour, minute=d.minute, second=0, microsecond=0)
                if d <= n: d += datetime.timedelta(days=1)
            return d.timestamp()
        except ValueError:
            pass
    raise SystemExit(red("✗ ") + 'Cannot read time "%s". Use "2026-12-01 03:00" or "03:00".' % s)


def apply_settings(a):
    # CLI flags override persisted settings, but only when actually given.
    if getattr(a, "cookies", None) is not None: core.SETTINGS["cookies_file"] = a.cookies
    if getattr(a, "cookies_from_browser", None) is not None: core.SETTINGS["cookies_browser"] = a.cookies_from_browser
    if getattr(a, "no_chapters", False): core.SETTINGS["chapters"] = False
    if getattr(a, "no_embed", False): core.SETTINGS["embed"] = False
    if getattr(a, "again", False): core.SETTINGS["skip_known"] = False
    if getattr(a, "sponsorblock", None): core.SETTINGS["sponsorblock"] = a.sponsorblock
    if getattr(a, "sb_cats", None): core.SETTINGS["sb_cats"] = [c.strip() for c in a.sb_cats.split(",") if c.strip()]
    if getattr(a, "downloader", None): core.SETTINGS["downloader"] = a.downloader
    if getattr(a, "concurrent_fragments", None): core.SETTINGS["concurrent_fragments"] = a.concurrent_fragments
    if getattr(a, "container", None): core.SETTINGS["container"] = a.container
    if getattr(a, "format_sort", None): core.SETTINGS["format_sort"] = a.format_sort
    if getattr(a, "sleep_interval", None) is not None: core.SETTINGS["sleep_interval"] = a.sleep_interval
    if getattr(a, "name_template", None): core.SETTINGS["name_template"] = a.name_template
    if getattr(a, "write_meta", False): core.SETTINGS["write_meta"] = True


def add_common(p):
    p.add_argument("--cookies", default=None, metavar="FILE", help="cookies.txt, when YouTube says 'confirm you are not a bot'")
    p.add_argument("--cookies-from-browser", default=None, metavar="BROWSER", help="chrome, firefox, edge, brave ...")


def add_dl_opts(d):
    d.add_argument("-a", "--audio", action="store_true", help="audio only (default: video)")
    d.add_argument("-q", "--quality", default="best", help="video: best/2160/1440/1080/720/480/360/240 (default best)")
    d.add_argument("-f", "--format", default="mp3", help="audio: mp3/m4a/opus/best (default mp3)")
    d.add_argument("-b", "--bitrate", default="192", help="mp3 kbps: 128/192/256/320 (default 192)")
    d.add_argument("-o", "--out", default=None, help="output folder (default ~/Downloads/Tuneget+)")
    d.add_argument("-j", "--jobs", default="3", help="parallel downloads: 1-8 or auto (default 3)")
    d.add_argument("--subs", default=None, metavar="LANGS", help="embed subtitles, e.g. en,ar")
    d.add_argument("--split-chapters", "--chapters", dest="chapters", action="store_true", help="split into one file per chapter")
    d.add_argument("--no-chapters", action="store_true", help="do not embed chapter markers (embedded by default)")
    d.add_argument("--no-embed", action="store_true", help="do not embed thumbnail and tags")
    d.add_argument("--limit", type=int, default=None, metavar="KB/S", help="speed limit in KB/s")
    d.add_argument("--again", action="store_true", help="download even if already in history")
    d.add_argument("--sponsorblock", default=None, choices=["off", "mark", "remove", "chapter"],
                   help="SponsorBlock: mark segments as chapters, remove them, or off (default off)")
    d.add_argument("--sb-cats", default=None, metavar="CATS",
                   help="SponsorBlock categories, comma separated (default sponsor,intro,outro,selfpromo,interaction)")
    d.add_argument("--downloader", default=None, choices=["auto", "native", "aria2c"],
                   help="download engine: auto uses aria2c when installed, else the built-in one (default auto)")
    d.add_argument("--concurrent-fragments", type=int, default=None, metavar="N",
                   help="parallel fragments for the built-in downloader (default 4)")
    d.add_argument("--container", default=None, choices=["mp4", "mkv", "webm"], help="output container (default mp4)")
    d.add_argument("--format-sort", default=None, metavar="ORDER", help="prefer formats, e.g. res,fps,codec (yt-dlp -S)")
    d.add_argument("--fps", type=int, default=None, metavar="N", help="max frame rate, e.g. 30 or 60")
    d.add_argument("--playlist-items", default=None, metavar="RANGE", help="only these playlist items, e.g. 1-10,20")
    d.add_argument("--min-duration", type=int, default=None, metavar="SEC", help="playlist filter: skip shorter videos")
    d.add_argument("--max-duration", type=int, default=None, metavar="SEC", help="playlist filter: skip longer videos")
    d.add_argument("--title-contains", default=None, metavar="TEXT", help="playlist filter: title must contain this text")
    d.add_argument("--section", dest="sections", action="append", default=None, metavar="START-END",
                   help="download only this part, e.g. 1:30-5:00 (repeatable)")
    d.add_argument("--write-meta", action="store_true", help="save .info.json, description and thumbnail next to the file")
    d.add_argument("--video-password", default=None, metavar="PW", help="password for a password-protected video")
    d.add_argument("--username", default=None, metavar="USER", help="site login (rarely needed)")
    d.add_argument("--password", default=None, metavar="PW", help="site password (rarely needed)")
    d.add_argument("--name-template", default=None, metavar="TPL",
                   help="filename template, e.g. '%(uploader)s - %(title)s.%(ext)s'")
    d.add_argument("--date-after", default=None, metavar="YYYY-MM-DD", help="playlist filter: only videos uploaded on/after this date")
    d.add_argument("--date-before", default=None, metavar="YYYY-MM-DD", help="playlist filter: only videos uploaded on/before this date")
    d.add_argument("--max-downloads", type=int, default=None, metavar="N", help="playlist: take at most N videos")
    d.add_argument("--break-on-existing", action="store_true", help="playlist: stop at the first video you already downloaded")
    d.add_argument("--template", default=None, metavar="NAME", help="apply a saved command template (see: tuneget+ template list)")
    d.add_argument("--remove-chapters", default=None, metavar="REGEX,REGEX", help="cut chapters whose title matches (e.g. 'Intro,Sponsor')")
    d.add_argument("--recode-video", default=None, choices=["mp4", "mkv", "webm", "avi", "mov", "flv"], help="re-encode the video into this format (slow)")
    d.add_argument("--remux-video", default=None, choices=["mp4", "mkv", "webm", "avi", "mov", "flv"], help="change the container without re-encoding")
    d.add_argument("--no-auto-subs", action="store_true", help="with --subs: only real subtitles, not auto-generated ones")
    d.add_argument("--sub-format", default=None, choices=["srt", "vtt", "ass", "lrc"], help="convert subtitles to this format")
    d.add_argument("--netrc", action="store_true", help="read logins from your ~/.netrc file")
    d.add_argument("--twofactor", default=None, metavar="CODE", help="two-factor code for a site login")
    d.add_argument("--min-views", type=int, default=None, metavar="N", help="skip videos with fewer than N views")
    d.add_argument("--max-age-limit", type=int, default=None, metavar="AGE", help="skip videos rated above this age (e.g. 18)")
    d.add_argument("--wait-for-video", type=int, default=None, metavar="MIN", help="if the video is a scheduled premiere/live, wait up to MIN minutes for it")
    d.add_argument("--extra-args", default=None, metavar="JSON",
                   help='any other yt-dlp option as JSON, e.g. \'{"sleep_interval": 5}\'')
    d.add_argument("--sleep-interval", type=int, default=None, metavar="SEC",
                   help="pause between requests (default 1; higher helps against bot checks)")
    add_common(d)


def build_parser():
    ap = argparse.ArgumentParser(prog="tuneget+", description="%s: download YouTube videos/playlists and Spotify playlists." % APP_NAME,
                                 epilog="Run 'tuneget+' with no arguments for the command menu.")
    ap.add_argument("--version", action="version", version="%s %s" % (APP_NAME, __version__))
    sub = ap.add_subparsers(dest="cmd", metavar="command")
    d = sub.add_parser("get", help="download one or more links (video, playlist, Spotify)",
                       description="Download videos, whole playlists or Spotify links. Several links at once.")
    d.add_argument("urls", nargs="+", metavar="URL")
    add_dl_opts(d)
    d.add_argument("--format-id", default=None, help="exact format id from 'tuneget+ info'")
    d.add_argument("--at", default=None, metavar="TIME", help='start later: "2026-12-01 03:00" or "03:00". Keep this window open.')
    d.add_argument("-y", "--yes", action="store_true", help="skip the preview question")
    pv = sub.add_parser("preview", help="look at links first: title, video or playlist, item count, chapters")
    pv.add_argument("urls", nargs="+", metavar="URL"); add_common(pv)
    an = sub.add_parser("info", help="formats (resolution, fps, codec, size), chapters and subtitle languages")
    an.add_argument("url"); an.add_argument("--json", action="store_true", help="raw JSON"); add_common(an)
    se = sub.add_parser("search", help="search YouTube and print links")
    se.add_argument("words", nargs="+"); se.add_argument("-n", type=int, default=10, help="how many results"); add_common(se)
    im = sub.add_parser("import", help="download every link in a text file (lines starting with # are ignored)")
    im.add_argument("file"); add_dl_opts(im)
    h = sub.add_parser("history", help="list downloaded items (or clear the list)")
    h.add_argument("--clear", action="store_true"); h.add_argument("-n", type=int, default=30, help="how many to show")
    s = sub.add_parser("subs", help="follow a channel or playlist and download new videos")
    ss = s.add_subparsers(dest="sub_cmd", metavar="action")
    sa = ss.add_parser("add", help="follow a link (existing videos count as already seen)")
    sa.add_argument("url"); sa.add_argument("--every", type=int, default=60, metavar="MIN", help="check interval in minutes (default 60)")
    sa.add_argument("-a", "--audio", action="store_true"); sa.add_argument("-q", "--quality", default="best")
    sa.add_argument("-f", "--format", default="mp3"); add_common(sa)
    ss.add_parser("list", help="show what you follow")
    sr = ss.add_parser("remove", help="stop following"); sr.add_argument("id", type=int)
    sc = ss.add_parser("check", help="check now and download anything new"); sc.add_argument("id", type=int, nargs="?"); add_common(sc)
    sw = ss.add_parser("watch", help="keep checking on schedule (leave this window open)"); add_common(sw)
    sub.add_parser("selftest", help="download a tiny public video, a 2-item playlist, audio, subtitle, SponsorBlock check and a Spotify track and report PASS/FAIL")
    sub.add_parser("health", help="check ffmpeg, yt-dlp, node, spotdl, aria2c, SponsorBlock and GPU encoders")
    tp = sub.add_parser("template", help="saved command templates: yt-dlp options you reuse with --template NAME")
    tp.add_argument("action", choices=["list", "save", "delete"]); tp.add_argument("name", nargs="?"); tp.add_argument("json", nargs="?")
    sub.add_parser("ytdlp-update", help="check for a new yt-dlp now and install it into the app data folder (used from the next start)")
    mr = sub.add_parser("media-refresh", help="ask Jellyfin or Plex to rescan (env JELLYFIN_URL/JELLYFIN_TOKEN or PLEX_URL/PLEX_TOKEN)")
    mr.add_argument("kind", choices=["jellyfin", "plex"])
    u = sub.add_parser("ui", help="open the graphical interface (its own window)")
    u.add_argument("--port", type=int, default=8765); u.add_argument("--no-open", action="store_true"); u.add_argument("--browser", action="store_true", help="use a browser tab instead of the native window")
    return ap


# ---------- commands ----------
def cmd_preview(urls):
    print(dim("Reading %d link(s)..." % len(urls)))
    items = core.preview(urls)
    tot = 0
    for i, x in enumerate(items, 1):
        if x.get("error"):
            print(" %d. %s  %s\n      %s" % (i, red("✗ cannot read"), x["url"], dim(x["error"]))); continue
        n = x.get("count") or 1
        tot += n
        kind = x["kind"] if x["kind"] == "video" else "%s · %d items" % (x["kind"], n)
        extra = (" · " + fmt_t(x["duration"]) if x.get("duration") else "") + (" · %d chapters" % len(x["chapters"]) if x.get("chapters") else "")
        print(" %d. %s\n      %s%s" % (i, bold(x["title"]), cyan(kind), dim(extra)))
        for ch in (x.get("chapters") or [])[:8]:
            print(dim("        %s  %s" % (fmt_t(ch["start"]), ch["title"])))
    print(bold("\n %d link(s), %d item(s)" % (len(items), tot)))
    return items


def run_downloads(m, urls, mode, a, opts):
    r = m.add(urls, mode, a.quality, a.format, a.bitrate, a.out, **opts)
    for u in r.get("skipped", []): print(yellow("↷ ") + "already downloaded, skipped: %s  (use --again to repeat)" % u)
    if r.get("filtered"): print(dim("  %d playlist item(s) filtered out (--min-duration/--max-duration/--title-contains)" % r["filtered"]))
    for e in r["errors"]: err("%s\n    %s" % (e["url"], e["error"]))
    if not r["added"]:
        return 1
    print(green("✓ ") + "%d item(s) queued" % len(r["added"]))
    tty = sys.stdout.isatty()
    last, seen, t0 = 0, {}, time.time()
    try:
        while True:
            s = m.snapshot()
            busy = [x for x in s if x["state"] not in ("done", "error", "cancelled")]
            done = sum(x["state"] == "done" for x in s)
            failed = sum(x["state"] in ("error", "cancelled") for x in s)
            if tty:
                lines = []
                act = [x for x in s if x["state"] in ("downloading", "processing")]
                for x in act[:8]:
                    st = x["state"]
                    sp = fmt_b(x["speed"]) + "/s" if x["speed"] and st == "downloading" else ("converting" if st == "processing" else "")
                    lines.append(" %-34s %s %5.1f%%  %11s  %s · left %s" % (x["title"][:34], bar(x["pct"]), x["pct"], sp, fmt_t(x["elapsed"]), fmt_t(x["eta"])))
                sched = [x for x in s if x["state"] == "scheduled"]
                if sched:
                    lines.append(dim(" %d scheduled for %s" % (len(sched), datetime.datetime.fromtimestamp(min(x["run_at"] for x in sched)).strftime("%Y-%m-%d %H:%M"))))
                tot = len(s) or 1
                lines.append(bold(" Overall %d/%d" % (done, len(s))) + " " + bar(100.0 * done / tot, 30) + " " + (red("%d failed" % failed) if failed else "") + dim("  waiting %d" % (len(s) - done - failed - len(act))))
                if last: sys.stdout.write("\x1b[%dA" % last)
                for l in lines: sys.stdout.write("\x1b[2K" + l + "\n")
                last = len(lines); sys.stdout.flush()
            else:
                for x in s:
                    if seen.get(x["id"]) != x["state"] and x["state"] in ("downloading", "done", "error"):
                        seen[x["id"]] = x["state"]
                        print("[%d/%d] %s: %s" % (done, len(s), x["state"], x["title"]), flush=True)
            if not busy:
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        m.cancel()
        print("\n" + yellow("Stopped. Unfinished items were cancelled."))
        return 130
    print()
    ok = 0
    for x in s:
        if x["state"] == "done":
            ok += 1
            via = (" via %s" % x["client"]) if x.get("client") else ""
            tries = (" (attempt %d)" % x["attempts"]) if x.get("attempts", 1) > 1 else ""
            print(green(" ✓ ") + x["title"] + dim("  → %s%s%s" % (x["file"], via, tries)))
        else:
            e = x["error"] or x["state"]
            print(red(" ✗ ") + "%s: %s" % (x["title"], e[:400]))
    total = sum(x["size"] or 0 for x in s if x["state"] == "done")
    print(bold("\n%d/%d downloaded" % (ok, len(s))) + (dim("  ·  %s  ·  %s  ·  folder: %s" % (fmt_b(total), fmt_t(time.time() - t0), a.out or core.default_dir())) if ok else ""))
    if tty and ok: sys.stdout.write("\a")
    return 0 if ok == len(s) else 2


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 2 and argv[0] == "--tg-window":   # internal: child process that owns the native window
        from . import desktop
        return desktop.window_main(argv[1])
    if len(argv) == 2 and argv[0] == "--tg-error":    # internal: small error dialog for icon launches
        from . import desktop
        return desktop.error_dialog_main(argv[1])
    ap = build_parser()
    if not argv:
        print_menu()
        if sys.stdin.isatty() and sys.stdout.isatty():
            try:
                if input(bold("  Open the graphical interface now? [Y/n] ")).strip().lower() in ("", "y", "yes"):
                    from .server import serve
                    return serve(8765, True)
            except (EOFError, KeyboardInterrupt):
                print()
        return 0
    a = ap.parse_args(argv)
    if not a.cmd:
        print_menu(); return 0
    try:
        return dispatch(a)
    except KeyboardInterrupt:
        print(); return 130
    except Exception as e:
        err(re.sub(r"\x1b\[[0-9;]*m", "", str(e))[:400]); return 1


def dispatch(a):
    if a.cmd == "ui":
        from .server import serve
        return serve(a.port, not a.no_open, allow_browser=a.browser)
    core.load_settings(core.Store())  # persisted settings first, CLI flags override below
    apply_settings(a)
    if a.cmd == "selftest":
        from . import selftest
        print(bold("Tuneget+ self test") + dim("  (real downloads of tiny public files, about 1 to 3 minutes)"))
        def prog(n, st, m):
            if st != "running":
                mark = green("PASS") if st == "PASS" else (yellow("SKIP") if st == "SKIP" else red("FAIL"))
                print(" %s  %-26s %s" % (mark, n, dim(m)))
        r = selftest.run(prog)
        bad = [x for x in r if x["status"] == "FAIL"]
        print("\n%d passed, %d skipped, %d failed" % (sum(x["status"] == "PASS" for x in r), sum(x["status"] == "SKIP" for x in r), len(bad)))
        return 1 if bad else 0
    if a.cmd == "health":
        d = core.diagnostics()
        def row(n, ok, extra=""): print(" %s %-8s %s" % (green("✓") if ok else red("✗"), n, dim(extra)))
        row("yt-dlp", d["yt_dlp"], d["yt_dlp"] + ("  (latest %s — run: tuneget+ ytdlp-update)" % d["ytdlp_latest"] if d.get("ytdlp_update") else ""))
        row("ffmpeg", d["ffmpeg"], "" if d["ffmpeg"] else "install it: needed for mp3, merging, chapters, subtitles")
        row("node", d["node"], "" if d["node"] else "optional, helps some YouTube links")
        row("aria2c", d["aria2c"], d.get("aria2c_version") or "faster downloads (sudo apt install aria2)")
        row("sponsorblock", d["sponsorblock"], "" if d["sponsorblock"] else "api unreachable (offline?) — --sponsorblock will fail")
        row("spotdl", d["spotdl"], d["spotdl"] or "needed for Spotify")
        row("NVENC", d["nvenc"], "NVIDIA encoder"); row("VAAPI", d["vaapi"], "Intel/AMD encoder")
        print(dim(" Player clients: android first, then default (bot-check fallback)"))
        print(dim(" Data folder: %s" % os.path.dirname(core.Store().db.execute("PRAGMA database_list").fetchone()[2])))
        return 0 if d["ffmpeg"] else 1
    if a.cmd == "template":
        st = core.Store()
        tpls = dict(core.SETTINGS.get("templates") or {})
        if a.action == "list":
            for n, t in tpls.items(): print(bold(n) + "  " + json.dumps(t, ensure_ascii=False))
            if not tpls: print(dim("no templates yet. Save one: tuneget+ template save NAME '{\"sleep_interval\": 5}'"))
            return 0
        if a.action == "delete":
            if tpls.pop(a.name or "", None) is None: err("no template named %r" % a.name); return 1
        else:
            try:
                t = json.loads(a.json or "")
                assert isinstance(t, dict) and a.name
            except Exception:
                err("usage: tuneget+ template save NAME '{\"yt_dlp_option\": value}'"); return 1
            tpls[a.name] = t
        core.SETTINGS["templates"] = tpls; core.save_settings(st)
        print(green("✓ ") + "saved"); return 0
    if a.cmd == "ytdlp-update":
        from . import ytdlp_live
        r = ytdlp_live.check_and_update()
        print((green("✓ ") if r["ok"] else red("✗ ")) + r["message"])
        return 0 if r["ok"] else 1
    if a.cmd == "media-refresh":
        print(green("✓ ") + core.refresh_media_server(a.kind)["status"]); return 0
    if a.cmd == "info":
        r = core.analyze(a.url)
        if a.json:
            print(json.dumps(r, indent=2, ensure_ascii=False)); return 0
        print(bold(r["title"]) + dim("  (%s%s%s)" % (r["kind"], ", %d items" % r["count"] if r["count"] > 1 else "", ", " + fmt_t(r["duration"]) if r.get("duration") else "")))
        if r.get("uploader"): print(dim(" by " + r["uploader"]))
        if r.get("client"): print(dim(" read via the %s player client" % r["client"]))
        if r["formats"]:
            print(bold("\n Formats") + dim("   use: tuneget+ get URL --format-id ID"))
            for f in r["formats"]: print("   %s %s" % (cyan(f["id"].ljust(12)), f["label"]))
        if r["chapters"]:
            print(bold("\n Chapters"))
            for ch in r["chapters"]: print("   %s  %s" % (fmt_t(ch["start"]), ch["title"]))
        if r["subtitles"]: print(bold("\n Subtitles ") + ", ".join(r["subtitles"][:30]))
        if r["kind"] != "video":
            for e in r["entries"][:15]: print("   • " + str(e["title"]))
            if r["count"] > 15: print(dim("   ... and %d more" % (r["count"] - 15)))
        return 0
    if a.cmd == "preview":
        cmd_preview([u for x in a.urls for u in core.split_links(x)]); return 0
    if a.cmd == "search":
        for i, x in enumerate(core.search_youtube(" ".join(a.words), a.n), 1):
            print(" %2d. %s  %s\n     %s" % (i, bold(x["title"]), dim("%s · %s" % (fmt_t(x["duration"]) if x["duration"] else "", x["channel"])), cyan(x["url"])))
        return 0
    if a.cmd == "history":
        st = core.Store()
        if a.clear:
            st.clear_history(); print(green("✓ ") + "history cleared"); return 0
        rows = st.history(a.n)
        if not rows: print(dim("Nothing downloaded yet.")); return 0
        for r in rows:
            print(" %s  %s  %s" % (datetime.datetime.fromtimestamp(r["done_at"]).strftime("%Y-%m-%d %H:%M"), bold(r["title"]), dim("%s · %s" % (fmt_b(r["size"]), r["file"]))))
        return 0
    if a.cmd == "subs":
        return cmd_subs(a)
    opts = {}
    if getattr(a, "subs", None): opts["subs"] = a.subs.split(",")
    if getattr(a, "chapters", False): opts["split_chapters"] = True
    if getattr(a, "limit", None): opts["ratelimit_kbps"] = a.limit
    if getattr(a, "format_id", None): opts["format_id"] = a.format_id
    if getattr(a, "again", False): opts["force"] = True
    if getattr(a, "at", None): opts["run_at"] = parse_when(a.at)
    if getattr(a, "sponsorblock", None): opts["sponsorblock"] = a.sponsorblock
    if getattr(a, "sb_cats", None): opts["sb_cats"] = [c.strip() for c in a.sb_cats.split(",") if c.strip()]
    if getattr(a, "downloader", None): opts["downloader"] = a.downloader
    if getattr(a, "concurrent_fragments", None): opts["concurrent_fragments"] = a.concurrent_fragments
    if getattr(a, "container", None): opts["container"] = a.container
    if getattr(a, "format_sort", None): opts["format_sort"] = a.format_sort
    if getattr(a, "fps", None): opts["fps"] = a.fps
    if getattr(a, "playlist_items", None): opts["playlist_items"] = a.playlist_items
    if getattr(a, "min_duration", None) is not None: opts["min_duration"] = a.min_duration
    if getattr(a, "max_duration", None) is not None: opts["max_duration"] = a.max_duration
    if getattr(a, "title_contains", None): opts["title_filter"] = a.title_contains
    if getattr(a, "sections", None): opts["sections"] = a.sections
    if getattr(a, "write_meta", False): opts["write_meta"] = True
    if getattr(a, "video_password", None): opts["video_password"] = a.video_password
    if getattr(a, "username", None): opts["username"] = a.username
    if getattr(a, "password", None): opts["password"] = a.password
    if getattr(a, "name_template", None): opts["name_template"] = a.name_template
    if getattr(a, "date_after", None): opts["date_after"] = a.date_after
    if getattr(a, "date_before", None): opts["date_before"] = a.date_before
    if getattr(a, "max_downloads", None): opts["max_downloads"] = a.max_downloads
    if getattr(a, "break_on_existing", False): opts["break_on_existing"] = True
    if getattr(a, "template", None): opts["template"] = a.template
    if getattr(a, "remove_chapters", None): opts["remove_chapters"] = a.remove_chapters
    if getattr(a, "recode_video", None): opts["recode_video"] = a.recode_video
    if getattr(a, "remux_video", None): opts["remux_video"] = a.remux_video
    if getattr(a, "no_auto_subs", False): opts["sub_auto"] = False
    if getattr(a, "sub_format", None): opts["sub_format"] = a.sub_format
    if getattr(a, "netrc", False): opts["netrc"] = True
    if getattr(a, "twofactor", None): opts["twofactor"] = a.twofactor
    if getattr(a, "wait_for_video", None): opts["wait_for_video"] = a.wait_for_video
    if getattr(a, "min_views", None): opts["min_views"] = a.min_views
    if getattr(a, "max_age_limit", None): opts["max_age_limit"] = a.max_age_limit
    if getattr(a, "sleep_interval", None) is not None: opts["sleep_interval"] = a.sleep_interval
    if getattr(a, "extra_args", None):
        try:
            opts["extra_args"] = json.loads(a.extra_args)
        except Exception:
            err("--extra-args must be valid JSON, e.g. '{\"sleep_interval\": 5}'"); return 1
    if a.cmd == "import":
        urls, res = core.parse_import_list(open(a.file, encoding="utf-8").read())
        for r in res:
            if r["status"] == "invalid": print(yellow("! ") + "line %s: %s" % (r["line"], r["message"]), file=sys.stderr)
        a.urls = urls
    else:
        a.urls = [u for x in a.urls for u in core.split_links(x)]
    if not a.urls:
        err("no links found"); return 1
    if a.cmd == "get" and sys.stdout.isatty() and sys.stdin.isatty() and not a.yes and len(a.urls) > 1:
        items = cmd_preview(a.urls)
        if input(bold("\n Download these? [Y/n] ")).strip().lower() not in ("", "y", "yes"):
            print(dim("Cancelled.")); return 0
        a.urls = [x["url"] for x in items if not x.get("error")]
    m = core.Manager(a.jobs, store=core.Store())
    return run_downloads(m, a.urls, "audio" if a.audio else "video", a, opts)


def cmd_subs(a):
    st = core.Store()
    m = core.Manager(3, store=st)
    sb = core.Subscriptions(m)
    if a.sub_cmd == "add":
        r = sb.add(a.url, a.every * 60, "audio" if a.audio else "video", a.quality, a.format)
        print(green("✓ ") + "following %s. New videos are downloaded when you run 'tuneget+ subs check' or keep 'tuneget+ subs watch' open." % bold(r["title"]))
        return 0
    if a.sub_cmd == "list" or not a.sub_cmd:
        rows = sb.list()
        if not rows: print(dim("You follow nothing yet. Try: tuneget+ subs add URL")); return 0
        for r in rows:
            lc = datetime.datetime.fromtimestamp(r["last_check"]).strftime("%Y-%m-%d %H:%M") if r["last_check"] else "never"
            print(" %s %s  %s\n      %s" % (cyan(str(r["id"]).ljust(3)), bold(r["title"]), dim("every %d min · last check %s" % (r["interval"] // 60, lc)), dim(r["url"])))
        return 0
    if a.sub_cmd == "remove":
        sb.remove(a.id); print(green("✓ ") + "removed"); return 0
    if a.sub_cmd == "check":
        tot = 0
        for r in [r for r in st.q("SELECT * FROM subs") if a.id in (None, r["id"])]:
            new = sb.check(r); tot += len(new)
            print(" %s: %s" % (bold(r["title"]), green("%d new" % len(new)) if new else dim("nothing new")))
        if tot:
            while any(x["state"] not in ("done", "error", "cancelled") for x in m.snapshot()): time.sleep(1)
            for x in m.snapshot(): print((green(" ✓ ") if x["state"] == "done" else red(" ✗ ")) + x["title"] + dim(" " + (x["error"] or "")))
        return 0
    if a.sub_cmd == "watch":
        print(green("✓ ") + "watching. Press Ctrl+C to stop.")
        while True: time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
