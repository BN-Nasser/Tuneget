# Tuneget+ Android — build handoff (v1.0.5, BUILDING 2026-11-30)

Status: **the app compiles, unit tests pass (13/13), lint passes, debug APK builds.**
APK: `app/build/outputs/apk/debug/app-debug.apk` — 33,150,423 bytes, package `com.tuneget.app`,
versionCode 2, versionName 1.0.5, arm64-v8a only, minSdk 26, targetSdk 34.
On-device testing is still MOHAMED's step (no emulator in this VM: no /dev/kvm).

## Toolchain (this VM, durable)
- JDK 17 Temurin at `~/android/jdk17/`; Gradle 8.7 at `~/android/gradle-8.7-bin/`;
  SDK at `~/android/sdk/` (platforms/android-34-ext12, build-tools 34.0.0, platform-tools r37.0.3).
- `~/android/jdk17/lib/security/cacerts` has the **Hatch Sandbox Egress CA** imported
  (alias `hatch-egress-ca`) — the sandbox MITMs TLS, Java must trust it or all downloads fail PKIX.
- SDK licenses accepted (`~/android/sdk/licenses/` — all 8, via `sdkmanager --licenses`).

## Build (use the wrapper — plain `gradle` will NOT work in this VM)
- Wrapper: `~/workspace/tuneget/sandbox-build.sh` (NOT in the repo — VM-only).
  It regenerates `~/.gradle/gradle.properties` with the CURRENT rotating egress-proxy
  password (read from `$https_proxy` at run time) and exports
  `JAVA_TOOL_OPTIONS=-Djava.net.preferIPv4Stack=true`.
- Build: `cd android && ~/workspace/tuneget/sandbox-build.sh assembleDebug`
  Tests: `... testDebugUnitTest` — Lint: `... lintDebug`
- Why the wrapper exists (do not rediscover):
  1. Gradle strips `-Djava.net.preferIPv4Stack` from `org.gradle.jvmargs` (daemon starts
     without it); the JVM then opens dual-stack IPv6 sockets and the sandbox answers
     every such connection with "Other TCP connections is turned off" — daemon comms
     AND Maven downloads both die. `JAVA_TOOL_OPTIONS` is the only way to force IPv4
     into the daemon JVM.
  2. The egress-proxy password ROTATES per session — it cannot be baked into
     gradle.properties (a stale password = "Connection reset" on every download).
  3. The proxy MITMs TLS (issuer: Hatch Sandbox Egress CA) — the CA must be in the JDK
     cacerts (see above), or Java TLS fails.
  4. `sdkmanager` is broken the same way; with `JAVA_TOOL_OPTIONS` set it works
     (`--proxy=http --proxy_host=hatch-egress-proxy --proxy_port=3128`, no auth needed
     on the IPv4 path).

## What 1.0.5 changed in the app (vs the old WIP)
- `Engine.kt`: client chain android → default → cookies (opt-in, file or browser);
  plain-language errors + fix hints; transient auto-retry (3x, 10s); SponsorBlock
  (mark/remove/chapter + categories); concurrent-fragments 4, retries 10, socket-timeout 30,
  retry-sleep, sleep interval; container/fps/format-sort; playlist items + duration/title
  filters; download sections; write-meta; video password/auth; filename templates;
  extra-args JSON with blocklist; cookies-from-browser setting (stored, unused on device);
  `Job.client` + `Job.attempts` in queue view; `sponsorblockCheck()`; yt-dlp self-update
  (`YoutubeDL.updateYoutubeDL()`, `ytdlpState` machine); extended settings + `settingsJson()`.
  Skipped on Android (documented in the file header): aria2c (no binary on device),
  load-aware queueing (phone schedulers differ), cookies-from-browser (Chrome's cookie DB
  is app-private on non-rooted Android — cookies.txt file path is the working route).
- `Updater.kt`: `state` + `file` in `statusJson()`; `check()` notifies the user BY ITSELF
  the first time an update is found; `download()` sets state; new `openInstaller()`.
- `Notifications.kt`: new `updateAvailable()` (channel "updates", id 9001).
- `App.kt`: `VERSION = "1.0.5"`; new "updates" notification channel.
- `LocalServer.kt`: `/api/config` + `/api/diagnostics` extended; new endpoints
  `/api/ytdlp/update`, `/api/ytdlp/status`, `/api/sponsorblock/check`, `/api/update/open`;
  `/api/add` + `/api/import` forward the full 1.0.5 option set.
- `SelfTest.kt`: 7 checks (SponsorBlock added); video steps run over the client chain.
- `Preview.kt`: `client` field in results.
- `assets/www/index.html`: desktop 1.0.5 copy + Android adaptations (done-branch text +
  "Open installer" button → `/api/update/open`; periodic auto-check every 30 min).
- `MediaStoreExport.kt`: API 29+ uses MediaStore.Downloads; API 26–28 falls back to a
  plain file copy into public Downloads/Tuneget+ (needs WRITE_EXTERNAL_STORAGE there;
  on failure the file stays in the app folder — caller handles null).
- `app/build.gradle`: versionCode 2, versionName "1.0.5".
- `LogicTest.kt`: 13 unit tests (bot-check/transient detection, explainError fixes,
  parseSection, sponsorBlockArgs, extra-args blocklist, client chain order, App.VERSION).

## Auto update-check icon (requirement, implemented)
- Header button `updb` with badge `.bdg` in `assets/www/index.html` (desktop 1.0.5 UI).
- Checks AUTOMATICALLY: on launch (`MainActivity` + JS `setTimeout(updCheck,1500)`) and
  every 30 minutes (`setInterval(updCheck, 30*60*1000)`). The user never taps to check.
- When an update is found: the badge/dot appears on the icon AND `Updater.check()`
  fires a system notification by itself (`Notifications.updateAvailable`, channel
  "updates"). Tapping the icon opens the update state / starts the download; when the
  APK is downloaded, tapping "Open installer" re-fires the system installer.
- Feed: `latest.json` — `Updater.check()` prefers `android_version`/`android_url`.
  NOTE: `latest.json` on main is still 1.0.4 / `android_version: "1.0.0"` with an
  `android_url` pointing at a v1.0.0 release APK that does not exist yet. After the
  v1.0.5 tag, CI (`android/.github/workflows/android-release.yml`) builds the signed
  APK (needs repo secrets `TG_KEYSTORE_B64` + `TG_STORE_PASS`, NOT yet added by MOHAMED)
  and the feed needs `android_version: "1.0.5"` + the real `android_url`.

## Release signing (NOT possible in this VM)
- No release keystore here (`keys/tuneget-release.keystore` does not exist).
  Debug APK is the goal; the signed release APK is built by CI on a `v*` tag push.
- Do NOT commit `local.properties` (has the local sdk.dir) or `build/` outputs.

## Design decisions (do not rediscover)
- Same UI as desktop: assets/www/index.html is the desktop 1.0.5 `tuneget/web/index.html`
  plus the two Android adaptations above. LocalServer.kt implements the desktop /api protocol.
- Engine: youtubedl-android 0.14.0 + ffmpeg 0.14.0 (jitpack). arm64-v8a only. minSdk 26, target 34.
- Spotify = embed-page scrape (Spotify.kt) + ytsearch resolve + ffmpeg retag/cover. No spotdl on Android.
- Downloads -> app-private files dir, then MediaStore/export copy into Download/Tuneget+.
- Update contract: UPDATE_URL in App.kt -> latest.json
  {version, released, notes, windows_url, linux_url, android_url}. GET /api/update/check,
  POST /api/update/download, "update" block in /api/state. Install via FileProvider.
- Session: WebView loads /?t=<token>, server sets TUNEGET_SESSION cookie; POSTs require it + Host 127.0.0.1.
- Icon: Play Ring concept 2 from assets/tuneget+-icon.svg (in this repo; rendered to PNGs, already in res/).

## Still to do (on-device, MOHAMED)
- Install the debug APK on his phone; run a real download (YouTube is blocked from this
  sandbox, so real downloads are device-only); check the auto update-check icon +
  notification; test cookies.txt fallback; verify the "Open installer" flow after an
  update download; confirm the app opens/works on his Android version.
- Release: add repo secrets `TG_KEYSTORE_B64` + `TG_STORE_PASS`, tag `v1.0.5`, update
  `latest.json` (`android_version` 1.0.5 + real `android_url`) after CI builds the APK.
