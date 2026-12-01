"""Build a single-file executable with PyInstaller: python build_exe.py  (run on the target OS).

Note: aria2c is NOT bundled (it is an external downloader, used automatically when
installed: Windows `winget install aria2.aria2`, Ubuntu `sudo apt install aria2`).
SponsorBlock needs no extra dependency (it is built into yt-dlp).
"""
import PyInstaller.__main__ as P, os
sep = ";" if os.name == "nt" else ":"
P.run(["tuneget_app.py", "--name", "tuneget+", "--onefile", "--clean", "--icon", "assets/tuneget+.ico",
       "--add-data", f"tuneget/web{sep}tuneget/web", "--add-data", f"assets{sep}assets", "--collect-all", "spotdl", "--collect-all", "yt_dlp",
       "--collect-all", "ytmusicapi", "--collect-all", "syncedlyrics", "--collect-all", "spotapi",
       "--collect-all", "spotipyfree", "--collect-all", "pykakasi", "--collect-all", "yt_dlp_ejs", "--collect-all", "PyQt6"])
