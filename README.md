<p align="center"><img src="assets/tuneget+-icon-512.png" width="120" alt="Tuneget+"></p>
<h1 align="center">Tuneget+</h1>
<p align="center"><b>YouTube and Spotify downloader with a premium app window and a full terminal.</b><br>
Paste links, preview what will be fetched, queue playlists, done.</p>

<p align="center"><img src="docs/tuneget+-demo.gif" width="620" alt="Tuneget+ in use"></p>
<p align="center"><sub>Recording of the real UI running here, with simulated queue entries (no real downloads in this recording).</sub></p>

## What you get

- **Videos and playlists**: several links at once, best quality down to 240p, or audio only (mp3, m4a, opus).
- **Per-link Preview**: press Preview next to any pasted link to see the playlist title, thumbnail, item list and count before anything downloads.
- **Collapsible playlists in the queue**: each playlist shows its progress on the header, folds smoothly, and remembers it.
- **Spotify**: tracks, albums, playlists (public), via [spotdl](https://github.com/spotdl/spotify-downloader).
- **Search, import list, subscriptions** (follow a channel, get new videos), **library**, **health** page and a **self test**.
- Subtitles, chapter markers, speed limit, schedule for later, Jellyfin/Plex refresh, dark and light theme.
- One engine for the app window and the terminal.

## What's new in 1.1.0

- **yt-dlp keeps itself fresh** (default on, Settings toggle and "Check now"): checked on start and periodically, verified, and rolled back if it fails a self-check. Desktop and Android.
- **Fewer bot-checks:** proxy, PO token, player-client order and fallback, retries with backoff, IPv4/IPv6 choice, sleep between requests, download archive, live-from-start. Impersonation is desktop-only.
- **SponsorBlock now really works on desktop** (the old modes were silently ignored by the yt-dlp Python API).
- **More control:** saved command templates, playlist date range and max videos, cut chapters by title, remux or re-encode, subtitle format, view-count and age filters, wait for premieres, netrc and 2FA, safe filenames, geo-bypass country, User-Agent and Referer.
- **Cookies:** paste a cookies.txt into Settings and import it (also on Android).
- **Follows your system light or dark theme** unless you pick one.
- **Security:** the local web UI now rejects cross-site and non-JSON POSTs and spoofed Host headers. The Android app was already protected by its per-session cookie.

## What's new in 1.0.6

- **Same app as 1.0.5, re-released under the new name:** the download files are now `tuneget+.exe` (Windows) and `tuneget+` (Linux), so the download buttons work again. No feature changes.

## What's new in 1.0.5

- **No more bot check (usually):** downloads now try the Android YouTube client first and fall back to the default clients, then to your cookies if you set them. The queue shows which client worked.
- **SponsorBlock:** `--sponsorblock mark` (chapters), `remove` (cut sponsors/intros out) or `chapter`, with `--sb-cats` to pick categories.
- **Faster downloads:** aria2c is used automatically when installed (`--downloader aria2c`), otherwise parallel fragments (`--concurrent-fragments`).
- **Playlist control:** `--playlist-items`, `--min-duration`, `--max-duration`, `--title-contains`; `--section` downloads only part of a video.
- **More formats:** `--container mp4/mkv/webm`, `--fps`, `--format-sort`, filename templates (`--name-template`), `--write-meta` (.info.json + description + thumbnail).
- **Login:** `--video-password`, `--username` / `--password` for protected videos.
- **Never a dead end:** network hiccups retry automatically; every error comes with a plain-language fix. Settings (cookies, SponsorBlock, downloader...) are saved between runs.
- **Keep yt-dlp fresh:** `tuneget+ ytdlp-update` (pip installs) or the Health tab button; the self test now has 7 checks including SponsorBlock.

## Screenshots

Dark and light, from the real UI (queue entries are simulated so the queue has something to show).

| Dark | Light |
|---|---|
| <img src="docs/link_dark.png"> | <img src="docs/link_light.png"> |
| <img src="docs/preview_dark.png"> | <img src="docs/preview_light.png"> |
| <img src="docs/groups_dark.png"> | <img src="docs/groups_light.png"> |
| <img src="docs/search_dark.png"> | <img src="docs/search_light.png"> |
| <img src="docs/spotify_dark.png"> | <img src="docs/spotify_light.png"> |
| <img src="docs/import_dark.png"> | <img src="docs/import_light.png"> |
| <img src="docs/subs_dark.png"> | <img src="docs/subs_light.png"> |
| <img src="docs/lib_dark.png"> | <img src="docs/lib_light.png"> |
| <img src="docs/health_dark.png"> | <img src="docs/health_light.png"> |

## Install

Tuneget+ needs **ffmpeg** (for mp3, merging, subtitles, chapters). Python 3.9+ is needed for every route except the ready-made exe.

### A. Windows or Linux program (no Python)
Open the [Releases page](https://github.com/BN-Nasser/TunegetPlus/releases/latest) and download `tuneget+.exe` (Windows) or `tuneget+` (Linux, then `chmod +x tuneget+`). They are built by GitHub Actions on every release.

### B. One command with pip (needs Python)
```
pip install "git+https://github.com/BN-Nasser/TunegetPlus.git"
tuneget+ ui
```
(pip needs git installed. The same install from the public repository was not yet tested by me on a clean machine; installing from a local copy of the folder was tested on Linux.)

### C. From a downloaded folder
Download the code as ZIP (Code, Download ZIP), unpack, then:
- Windows: double-click `run.bat`
- Linux/macOS: `./run.sh`
- or `pip install .` then `tuneget+ ui`

### Install ffmpeg
Windows: `winget install ffmpeg` · macOS: `brew install ffmpeg` · Debian/Ubuntu: `sudo apt install ffmpeg`

## Check it works on your machine

```
tuneget+ selftest
```
(or Health tab, Run self test). It downloads a tiny public video, a 2-item playlist (first seconds only), extracts an mp3, fetches a subtitle, checks chapter embedding with ffmpeg, checks the SponsorBlock API, and reads and downloads a Spotify track. Each line says PASS, FAIL or SKIP with the reason. If YouTube answers with a bot check, the report tells you to use cookies (see below).

## Terminal: every command

Run `tuneget+` with no arguments for a menu. Add `--help` to any command. On Windows use `tuneget+.exe`.

| Command | What it does |
|---|---|
| `tuneget+ get URL [URL...]` | Download videos, playlists, Spotify links. Several at once. A bare 11-character YouTube id works too. With several links it shows the preview and asks first (`-y` skips). |
| `tuneget+ preview URL [URL...]` | Title, video or playlist, item count, duration, chapters. Downloads nothing. |
| `tuneget+ info URL [--json]` | Exact formats (id, resolution, fps, codec, size), chapters, subtitle languages. |
| `tuneget+ search WORDS [-n 10]` | Search YouTube and print links. |
| `tuneget+ import FILE` | Download every link in a text file (lines starting with `#` are ignored). Same options as `get`. |
| `tuneget+ history [-n 30] [--clear]` | List downloaded items or clear the list. |
| `tuneget+ subs add URL [--every MIN] [-a] [-q] [-f]` | Follow a channel or playlist. Existing videos count as seen. |
| `tuneget+ subs list / remove ID / check [ID] / watch` | List, stop following, check now, or keep checking (leave the window open). |
| `tuneget+ selftest` | Real checks on this computer with PASS/FAIL and reasons. |
| `tuneget+ health` | Checks yt-dlp, ffmpeg, node, spotdl, NVENC, VAAPI. |
| `tuneget+ ytdlp-update` | Update yt-dlp to the latest release (pip installs only) |
| `tuneget+ media-refresh jellyfin\|plex` | Ask your media server to rescan (env `JELLYFIN_URL`+`JELLYFIN_TOKEN` or `PLEX_URL`+`PLEX_TOKEN`). |
| `tuneget+ ui [--port 8765] [--no-open]` | Open the app window. |

Options for `get` and `import`:

| Option | Meaning |
|---|---|
| `-a`, `-f mp3/m4a/opus/best`, `-b 128/192/256/320` | Audio only, audio format, mp3 bitrate |
| `-q best/2160/1440/1080/720/480/360/240` | Video quality |
| `--format-id ID` | Exact format from `tuneget+ info` (get only) |
| `-o FOLDER`, `-j N` | Output folder, parallel downloads |
| `--subs en,ar` | Embed subtitles |
| `--split-chapters` | One file per chapter |
| `--no-chapters` | Do not embed chapter markers (embedded by default) |
| `--no-embed` | No embedded thumbnail and tags |
| `--limit KB/S` | Speed limit |
| `--at "2026-12-01 03:00"` or `--at 03:00` | Start later (get only). Keep the window open. |
| `--again` | Download even if already in history |
| `--cookies FILE`, `--cookies-from-browser chrome` | When YouTube says "confirm you are not a bot" |
| `--sponsorblock mark/remove/chapter/off` | SponsorBlock: mark segments as chapters, cut them out, or off |
| `--sb-cats a,b,c` | SponsorBlock categories (default sponsor,intro,outro,selfpromo,interaction) |
| `--downloader auto/native/aria2c` | aria2c (if installed) for faster parallel downloads, else built-in |
| `--concurrent-fragments N` | Parallel fragments for the built-in downloader (default 4) |
| `--container mp4/mkv/webm` | Output container (default mp4) |
| `--format-sort ORDER` | Prefer formats, e.g. res,fps,codec |
| `--fps N` | Max frame rate |
| `--playlist-items RANGE` | Only these playlist items, e.g. 1-10,20 |
| `--min-duration/--max-duration SEC` | Playlist filter by video length |
| `--title-contains TEXT` | Playlist filter by title |
| `--section START-END` | Download only this part of a video, e.g. 1:30-5:00 (repeatable) |
| `--write-meta` | Save .info.json, description and thumbnail next to the file |
| `--video-password PW`, `--username U`, `--password P` | Login for protected videos |
| `--name-template TPL` | Filename template, e.g. '%(uploader)s - %(title)s.%(ext)s' |
| `--extra-args JSON` | Any other yt-dlp option as JSON, e.g. '{"sleep_interval": 5}' |
| `--sleep-interval SEC` | Pause between requests (default 1; higher helps against bot checks) |
| `-y` | Skip the preview question (get only) |

```
tuneget+ get "https://youtube.com/playlist?list=..." "https://open.spotify.com/playlist/..." -a -f mp3 -b 320 -o ~/Music
tuneget+ get LINK1 LINK2 -q 1080 --subs en --limit 2000
tuneget+ preview LINK1 LINK2
tuneget+ get LINK --cookies-from-browser chrome
```
Live progress shows one line per item (bar, percent, speed, elapsed, time left) plus an overall bar. Ctrl+C cancels what is left.

## YouTube "confirm you are not a bot"
Servers, VPNs and some home networks get this check. Use `--cookies-from-browser chrome` (while logged in to YouTube in that browser) or `--cookies cookies.txt`, or enter it on the Health tab.

## What is tested (honest status)

| Area | Status |
|---|---|
| Terminal commands, live progress, audio mp3 and video with subtitles, history, import, schedule, subscriptions, search, info, Ctrl+C cancel | Tested on Linux (1.0.4) |
| App window: link rows, per-link preview, collapsible playlists, tabs, dark/light, Ctrl+Enter, .txt drop | Tested on Linux in headless Chrome (1.0.4) |
| Chapter embedding | Tested with ffmpeg on a generated video |
| `pip install` of this folder (local copy) | Tested on Linux (1.0.4) |
| 1.0.5 changes (Android player client first, SponsorBlock, aria2c, playlist filters, sections, yt-dlp update, saved settings) | Verified by code review + syntax check in the VM only. The live `tuneget+ selftest` and real downloads were NOT run there: running cloned code tripped an execution-risk check. Please run `tuneget+ selftest` on your own machine — it now reports which player client worked. |
| Windows exe | Built by GitHub Actions and `--version` runs there. Nothing else tested on Windows |
| Spotify download, `--split-chapters` on a real video, cookies from a real browser, GPU encoders, Jellyfin/Plex | Not tested end to end (the test server is blocked by YouTube's bot check, no GPU, no media server) |
| Embedded icon in the exe | See release notes |

## Personal use
Tuneget+ is a personal project shared as is, without promise or warranty and without support.

## Limits
- Public Spotify playlists only. Spotify audio is protected, so songs are matched and downloaded from YouTube.
- Only download what you have the right to download.
