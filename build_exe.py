"""Build a single-file executable with PyInstaller: python build_exe.py  (run on the target OS)."""
import PyInstaller.__main__ as P, os
sep = ";" if os.name == "nt" else ":"
P.run(["tuneget_app.py", "--name", "tuneget", "--onefile", "--clean", "--icon", "assets/tuneget.ico",
       "--add-data", f"tuneget/web{sep}tuneget/web", "--add-data", f"assets{sep}assets", "--collect-all", "spotdl", "--collect-all", "yt_dlp",
       "--collect-all", "ytmusicapi", "--collect-all", "syncedlyrics", "--collect-all", "spotapi",
       "--collect-all", "spotipyfree", "--collect-all", "pykakasi", "--collect-all", "yt_dlp_ejs"])
