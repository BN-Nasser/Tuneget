package com.tuneget.app

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * In-app update check (same contract as the desktop app):
 * GET UPDATE_URL -> {version, notes, windows_url, linux_url, android_url, released}.
 * Silent on any failure. Download lands in the update cache and opens the system installer.
 */
class Updater(private val app: Context) {

    @Volatile var latest: String? = null
    @Volatile var notes: String = ""
    @Volatile var url: String = ""
    @Volatile var available: Boolean = false
    @Volatile var checking: Boolean = false
    @Volatile var downloading: Boolean = false
    @Volatile var pct: Double = 0.0
    @Volatile var error: String = ""
    @Volatile var apkFile: File? = null
    /** idle | checking | downloading | done | error — mirrors the desktop update STATE. */
    @Volatile var state: String = "idle"

    fun statusJson(): JSONObject = JSONObject().apply {
        put("current", App.VERSION)
        put("state", state)
        put("checking", checking)
        put("available", available)
        put("latest", latest ?: JSONObject.NULL)
        put("notes", notes)
        put("url", url)
        put("downloading", downloading)
        put("pct", Math.round(pct * 10) / 10.0)
        put("file", apkFile?.absolutePath ?: JSONObject.NULL)
        put("error", error)
    }

    /** One silent check; safe to call from any thread. Notifies the user by itself
     *  the first time an update is found (badge in the UI + system notification). */
    fun check(): JSONObject {
        if (checking) return statusJson()
        checking = true
        state = "checking"
        error = ""
        try {
            val c = URL(App.UPDATE_URL).openConnection() as HttpURLConnection
            c.connectTimeout = 6000
            c.readTimeout = 6000
            val body = c.inputStream.bufferedReader().readText()
            c.disconnect()
            val j = JSONObject(body)
            // android_version wins when present: latest.json shares one feed with the desktop app,
            // whose version field tracks the desktop release, not ours.
            val v = j.optString("android_version").ifEmpty { j.optString("version") }
            if (v.isNotEmpty() && compareVersions(v, App.VERSION) > 0) {
                val wasAvailable = available
                latest = v
                notes = j.optString("notes")
                url = j.optString("android_url")
                available = url.isNotEmpty()
                if (available) {
                    state = "idle"
                    if (!wasAvailable) Notifications.updateAvailable(app, v, notes)
                }
            } else {
                state = "idle"
            }
        } catch (_: Exception) {
            // silent by design
            state = "idle"
        } finally {
            checking = false
        }
        return statusJson()
    }

    /** Download the APK with progress, then fire the system package installer. */
    fun download(onDone: (Boolean) -> Unit = {}) {
        if (downloading || url.isEmpty()) return
        downloading = true
        state = "downloading"
        pct = 0.0
        error = ""
        Thread {
            try {
                val dir = File(app.cacheDir, "updates").apply { mkdirs() }
                val out = File(dir, "tuneget+-$latest.apk")
                val c = URL(url).openConnection() as HttpURLConnection
                c.connectTimeout = 15000
                c.readTimeout = 30000
                val total = c.contentLengthLong
                c.inputStream.use { input ->
                    out.outputStream().use { o ->
                        val buf = ByteArray(64 * 1024)
                        var got = 0L
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            o.write(buf, 0, n)
                            got += n
                            if (total > 0) pct = got * 100.0 / total
                        }
                    }
                }
                c.disconnect()
                apkFile = out
                state = "done"
                install(out)
                onDone(true)
            } catch (e: Exception) {
                error = (e.message ?: "download failed").take(200)
                state = "error"
                onDone(false)
            } finally {
                downloading = false
            }
        }.start()
    }

    /** Re-open the system installer for an already-downloaded APK (the "Open installer" button). */
    fun openInstaller() {
        val f = apkFile
        if (f != null && f.exists()) install(f)
    }

    private fun install(apk: File) {
        val uri = FileProvider.getUriForFile(app, "com.tuneget.app.fileprovider", apk)
        val i = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        app.startActivity(i)
    }

    companion object {
        /** 1 when a > b, -1 when a < b, 0 when equal, on dotted numeric versions. */
        fun compareVersions(a: String, b: String): Int {
            val pa = a.removePrefix("v").split('.').map { it.toIntOrNull() ?: 0 }
            val pb = b.removePrefix("v").split('.').map { it.toIntOrNull() ?: 0 }
            for (i in 0 until maxOf(pa.size, pb.size)) {
                val x = pa.getOrElse(i) { 0 }
                val y = pb.getOrElse(i) { 0 }
                if (x != y) return if (x > y) 1 else -1
            }
            return 0
        }
    }
}
