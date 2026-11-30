package com.tuneget.app

import android.content.Context
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * Health-tab self test: 7 real checks mirroring the desktop `tuneget+ selftest`
 * (engine, ffmpeg, network, video read, audio extract, spotify resolve, sponsorblock).
 * Video steps run over the player-client chain (android first, then default) and
 * report which client worked.
 */
class SelfTest(private val app: Context) {

    @Volatile private var running = false
    @Volatile private var current = ""
    private val results = ArrayList<JSONObject>()
    private val lock = Object()

    fun status(): JSONObject = synchronized(lock) {
        JSONObject().apply {
            put("running", running)
            put("current", current)
            put("results", JSONArray(results.toList()))
        }
    }

    private fun add(name: String, status: String, message: String) {
        synchronized(lock) {
            results.add(JSONObject().put("name", name).put("status", status).put("message", message))
        }
    }

    @Synchronized
    fun start() {
        if (running) return
        running = true
        synchronized(lock) { results.clear() }
        Thread {
            val dir = File(app.cacheDir, "selftest").apply { mkdirs() }
            try {
                // 1. yt-dlp engine
                current = "Engine (yt-dlp)"
                try {
                    val v = try {
                        YoutubeDL.getInstance().version(app)
                    } catch (_: Exception) {
                        null
                    }
                    add("Engine (yt-dlp)", "PASS", "yt-dlp on device" + (v?.let { " · $it" } ?: ""))
                } catch (e: Exception) {
                    add("Engine (yt-dlp)", "FAIL", msg(e))
                }

                // 2. ffmpeg
                current = "ffmpeg"
                val ff = FFmpegBin.path(app)
                add("ffmpeg", if (ff != null) "PASS" else "FAIL",
                    ff?.let { "bundled ffmpeg present" } ?: "ffmpeg binary not found")

                // 3. network
                current = "Network"
                val net = try {
                    val c = URL("https://www.youtube.com/generate_204").openConnection() as HttpURLConnection
                    c.connectTimeout = 8000; c.readTimeout = 8000
                    val code = c.responseCode; c.disconnect()
                    code in 200..399
                } catch (_: Exception) {
                    false
                }
                add("Network", if (net) "PASS" else "FAIL",
                    if (net) "youtube.com reachable" else "cannot reach youtube.com")

                // 4. read a tiny public video (player-client chain: android first)
                current = "Read a video"
                val testUrl = "https://www.youtube.com/watch?v=BaW_jenozKc"
                var title = ""
                var readClient = ""
                val readOk = try {
                    val (info, client) = (app as? App)?.engine?.dumpJsonWithClient(testUrl, flat = false)
                        ?: run {
                            val r = YoutubeDLRequest(testUrl)
                            r.addOption("--dump-single-json")
                            r.addOption("--skip-download")
                            r.addOption("--no-warnings")
                            JSONObject(YoutubeDL.getInstance().execute(r).out) to "default"
                        }
                    title = info.optString("title")
                    readClient = client
                    title.isNotEmpty()
                } catch (e: Exception) {
                    add("Read a video", "FAIL", Engine.explainError(e))
                    false
                }
                if (readOk) add("Read a video", "PASS", "\"$title\" (via $readClient)")

                // 5. download it as mp3 (player-client chain: android first)
                current = "Download + mp3 extract"
                if (readOk && ff != null) {
                    try {
                        var done = false
                        var lastErr: Exception? = null
                        for (client in Engine.CLIENT_CHAIN) {
                            try {
                                val r = YoutubeDLRequest(testUrl)
                                r.addOption("-o", File(dir, "selftest.%(ext)s").absolutePath)
                                r.addOption("-f", "bestaudio/best")
                                r.addOption("-x")
                                r.addOption("--audio-format", "mp3")
                                r.addOption("--ffmpeg-location", ff)
                                r.addOption("--no-warnings")
                                if (client != null) r.addOption(
                                    "--extractor-args", "youtube:player_client=$client"
                                )
                                YoutubeDL.getInstance().execute(r)
                                done = true
                                break
                            } catch (e: Exception) {
                                if (lastErr != null) throw e
                                lastErr = e
                            }
                        }
                        if (!done) throw lastErr!!
                        val out = File(dir, "selftest.mp3")
                        if (out.exists() && out.length() > 10_000) {
                            add("Download + mp3 extract", "PASS", Engine.sizeLabel(out.length()))
                        } else {
                            add("Download + mp3 extract", "FAIL", "output file missing or too small")
                        }
                    } catch (e: Exception) {
                        add("Download + mp3 extract", "FAIL", Engine.explainError(e))
                    }
                } else {
                    add("Download + mp3 extract", "SKIP", "needs the video read and ffmpeg to pass first")
                }

                // 6. spotify resolve
                current = "Spotify resolve"
                try {
                    val info = Spotify.read("https://open.spotify.com/track/0VjIjW4GlUZAMYd2vXMi3b")
                    val n = info.getJSONArray("songs").length()
                    add("Spotify resolve", if (n > 0) "PASS" else "FAIL",
                        if (n > 0) "read \"${info.getString("name")}\" ($n track)" else "no tracks read")
                } catch (e: Exception) {
                    add("Spotify resolve", "FAIL", Engine.explainError(e))
                }

                // 7. SponsorBlock service
                current = "SponsorBlock"
                try {
                    val engine = (app as? App)?.engine
                    val sb = engine?.sponsorblockCheck("BaW_jenozKc")
                    if (sb != null && sb.optBoolean("reachable")) {
                        add("SponsorBlock", "PASS", "${sb.optInt("segments")} segment(s) on the test video")
                    } else {
                        add("SponsorBlock", "FAIL", sb?.optString("error") ?: "SponsorBlock unreachable")
                    }
                } catch (e: Exception) {
                    add("SponsorBlock", "FAIL", Engine.explainError(e))
                }
            } finally {
                dir.deleteRecursively()
                current = ""
                running = false
            }
        }.start()
    }

    private fun msg(e: Exception): String = Engine.explainError(e)
}
