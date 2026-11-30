"""Update check. Looks at latest.json in the public releases-only repo. Silent on failure."""
import json, os, sys, threading, urllib.request
from . import __version__

UPDATE_URL = "https://raw.githubusercontent.com/BN-Nasser/TunegetPlus/main/latest.json"
STATE = {"state": "idle", "pct": 0, "file": "", "error": ""}


def _url():
    return os.environ.get("TUNEGET_UPDATE_URL") or UPDATE_URL


def _vt(v):
    out = []
    for p in str(v).lstrip("vV").split("."):
        d = "".join(ch for ch in p if ch.isdigit())
        out.append(int(d or 0))
    return tuple(out)


def asset_key():
    return "windows_url" if sys.platform.startswith("win") else "linux_url"


def check():
    r = {"current": __version__, "latest": __version__, "notes": "", "url": "", "available": False, "ok": False}
    try:
        req = urllib.request.Request(_url(), headers={"User-Agent": "Tuneget+/" + __version__, "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=8) as f:
            d = json.loads(f.read().decode("utf-8"))
        r.update(latest=str(d.get("version", __version__)), notes=d.get("notes", ""), url=d.get(asset_key(), ""),
                 released=d.get("released", ""), ok=True)
        r["available"] = _vt(r["latest"]) > _vt(__version__) and bool(r["url"])
    except Exception as e:
        r["error"] = str(e)[:120]
    return r


def start_download(dest_dir):
    if STATE["state"] == "downloading":
        return STATE
    c = check()
    if not c["available"]:
        STATE.update(state="error", error="No newer version")
        return STATE
    STATE.update(state="downloading", pct=0, file="", error="")
    def work():
        try:
            os.makedirs(dest_dir, exist_ok=True)
            name = os.path.basename(c["url"].split("?")[0]) or "tuneget+-update"
            path = os.path.join(dest_dir, name)
            with urllib.request.urlopen(urllib.request.Request(c["url"], headers={"User-Agent": "Tuneget+"}), timeout=30) as f, open(path + ".part", "wb") as o:
                total = int(f.headers.get("Content-Length") or 0); got = 0
                while True:
                    b = f.read(1 << 16)
                    if not b:
                        break
                    o.write(b); got += len(b)
                    if total:
                        STATE["pct"] = round(got * 100 / total, 1)
            os.replace(path + ".part", path)
            if not sys.platform.startswith("win"):
                os.chmod(path, 0o755)
            STATE.update(state="done", pct=100, file=path)
        except Exception as e:
            STATE.update(state="error", error=str(e)[:160])
    threading.Thread(target=work, daemon=True).start()
    return STATE
