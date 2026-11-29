# Tuneget Android - build handoff (v1.0.0 work in progress)

Project: /downloads/tuneget-android (restore this zip to the same path if the sandbox was reset).
Toolchain (DataLab recipe): $HOME/android/{jdk17, gradle-8.7, sdk} ; sdk has platform 34 + build-tools 34.
If $HOME/android is gone: re-download Temurin 17 (adoptium API), gradle-8.7-bin.zip, commandlinetools-linux-11076708_latest.zip,
then: yes | sdk/cmdline-tools/latest/bin/sdkmanager --sdk_root=$HOME/android/sdk "platforms;android-34" "build-tools;34.0.0" "platform-tools"

Build:
  export JAVA_HOME=$HOME/android/jdk17 ANDROID_HOME=$HOME/android/sdk PATH=$JAVA_HOME/bin:$HOME/android/gradle-8.7/bin:$PATH
  export TG_STORE_PASS=$(cat keys/STORE_PASS.txt)
  gradle --no-daemon assembleRelease
  APK: app/build/outputs/apk/release/app-release.apk (signed, alias tuneget, keys/tuneget-release.keystore)

Design decisions (do not rediscover):
- Same UI as desktop: assets/www/index.html is a verbatim copy of repo tuneget-app/tuneget/web/index.html (v1.0.3,
  pushed Nov 29). LocalServer.kt implements the desktop /api protocol; android.css injected at serve time for phone widths.
- Engine: youtubedl-android 0.14.0 + ffmpeg 0.14.0 (jitpack). arm64-v8a only. minSdk 26, target 34.
- Spotify = embed-page scrape (Spotify.kt) + ytsearch resolve + ffmpeg retag/cover. No spotdl on Android.
- Downloads -> app-private files dir, then MediaStore copy into Download/Tuneget (no storage permission).
- Update contract: UPDATE_URL in App.kt -> raw.githubusercontent.com/BN-Nasser/Tuneget-releases/main/latest.json
  {version, released, notes, windows_url, linux_url, android_url}. GET /api/update/check, POST /api/update/download,
  "update" block in /api/state. Install via FileProvider. (Repo approved by Mohamed Nov 29; desktop agent creates it.)
- Session: WebView loads /?t=<token>, server sets TUNEGET_SESSION cookie; POSTs require it + Host 127.0.0.1.
- Icon: Play Ring concept 2 from tuneget-app/assets/tuneget-icon.svg (rendered to PNGs, already in res/).

Still to do after build compiles:
- Fix compile errors, run unit tests (app/src/test), headless-Chrome UI check at 412x915 against a mock server,
  verify APK with apksigner/aapt, publish APK + source zip to BN-Nasser/Tuneget-releases release via cloud browser
  (vault login "GitHub BN-Nasser", config-h worked for DataLab), then report REAL vs UNTESTED honestly
  (no emulator here: no /dev/kvm; YouTube is blocked from this sandbox, so real downloads are device-only).
