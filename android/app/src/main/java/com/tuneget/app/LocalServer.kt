package com.tuneget.app

import fi.iki.elonen.NanoHTTPD
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream

/**
 * Loopback-only server speaking exactly the desktop's /api protocol, so the SAME
 * index.html runs unchanged in the Android WebView. POSTs require the per-session
 * cookie handed to the WebView at load time.
 */
class LocalServer(private val app: App, port: Int) : NanoHTTPD("127.0.0.1", port) {

    private val engine: Engine get() = app.engine
    private val selftest = SelfTest(app)

    private fun json(o: Any): Response =
        newFixedLengthResponse(Response.Status.OK, "application/json; charset=utf-8", o.toString())

    private fun err(code: Response.Status, msg: String): Response =
        newFixedLengthResponse(code, "application/json; charset=utf-8",
            JSONObject().put("error", msg).toString())

    private fun asset(name: String, mime: String): Response {
        val bytes = try {
            app.assets.open(name).readBytes()
        } catch (_: Exception) {
            return err(Response.Status.NOT_FOUND, "not found")
        }
        return newFixedLengthResponse(Response.Status.OK, mime, ByteArrayInputStream(bytes), bytes.size.toLong())
    }

    private fun hasSession(session: IHTTPSession): Boolean {
        val cookie = session.headers["cookie"] ?: return false
        return cookie.contains("TUNEGET_SESSION=${app.sessionToken}")
    }

    override fun serve(session: IHTTPSession): Response {
        val uri = session.uri ?: "/"
        try {
            if (session.method == Method.GET) return get(session, uri)
            if (session.method == Method.POST) return post(session, uri)
        } catch (e: Exception) {
            return err(Response.Status.OK, (e.message ?: e.toString()).take(300))
        }
        return err(Response.Status.NOT_FOUND, "not found")
    }

    private fun get(session: IHTTPSession, uri: String): Response {
        when (uri) {
            "/", "/index.html" -> {
                val tokenOk = session.parms["t"] == app.sessionToken
                if (!tokenOk && !hasSession(session)) return err(Response.Status.FORBIDDEN, "forbidden")
                var html = String(app.assets.open("www/index.html").readBytes(), Charsets.UTF_8)
                    .replace("__APP__", App.APP_NAME)
                    .replace("spotdl reads the track list", "Tuneget+ reads the track list")
                    .replace("</head>", "<link rel=\"stylesheet\" href=\"/android.css\"></head>")
                val r = newFixedLengthResponse(Response.Status.OK, "text/html; charset=utf-8", html)
                r.addHeader("Set-Cookie", "TUNEGET_SESSION=${app.sessionToken}; Path=/; SameSite=Strict")
                r.addHeader("Cache-Control", "no-store")
                return r
            }
            "/android.css" -> return asset("www/android.css", "text/css; charset=utf-8")
            "/icon.png" -> return asset("www/icon.png", "image/png")
            "/favicon.ico" -> return asset("www/icon.png", "image/png")
        }
        if (!hasSession(session)) return err(Response.Status.FORBIDDEN, "forbidden")
        return when (uri) {
            "/api/state" -> json(JSONObject().apply {
                put("jobs", JSONArray(engine.snapshot()))
                put("update", app.updater.statusJson())
            })
            "/api/config" -> json(JSONObject().apply {
                put("app", App.APP_NAME)
                put("version", App.VERSION)
                put("outdir", engine.defaultOutdir())
                put("ffmpeg", FFmpegBin.path(app) != null)
                put("video_q", JSONArray(Engine.VIDEO_QUALITIES))
                put("audio_fmt", JSONArray(Engine.AUDIO_FORMATS))
                put("bitrates", JSONArray(Engine.AUDIO_BITRATES))
                put("platform", "android")
                put("update", app.updater.statusJson())
                // 1.0.5 desktop parity (the shared index.html reads these)
                put("sponsorblock_modes", JSONArray(Engine.SPONSORBLOCK_MODES))
                put("sb_cats", JSONArray(Engine.SB_ALL_CATS))
                put("sb_default_cats", JSONArray(Engine.SB_DEFAULT_CATS))
                put("downloaders", JSONArray(Engine.DOWNLOADERS))
                put("containers", JSONArray(Engine.CONTAINERS))
                put("name_templates", JSONObject(Engine.NAME_TEMPLATES))
                put("aria2c", false)
                put("aria2c_version", "")
                put("sponsorblock_ok", JSONObject.NULL)
                put("player_clients", JSONArray(engine.clientChain().map { it ?: "default" }))
                put("ytdlp_latest", JSONObject.NULL)
                put("ytdlp_update", false)
                put("settings", engine.settingsJson())
            })
            "/api/history" -> json(JSONObject().put("items", JSONArray(engine.store.history())))
            "/api/diagnostics" -> json(diagnostics())
            "/api/subs" -> json(JSONObject().put("items", JSONArray(engine.subscriptions.list())))
            "/api/selftest" -> json(selftest.status())
            "/api/update/check" -> json(app.updater.check())
            "/api/ytdlp/status" -> json(JSONObject(engine.ytdlpState.toString()).put("enabled", engine.settingsYtdlpAuto()))
            else -> err(Response.Status.NOT_FOUND, "not found")
        }
    }

    private fun post(session: IHTTPSession, uri: String): Response {
        val host = session.headers["host"] ?: ""
        if (!host.startsWith("127.0.0.1") && !host.startsWith("localhost")) {
            return err(Response.Status.FORBIDDEN, "forbidden")
        }
        if (!hasSession(session)) return err(Response.Status.FORBIDDEN, "forbidden")
        val files = HashMap<String, String>()
        session.parseBody(files)
        val d = try {
            JSONObject(files["postData"] ?: "{}")
        } catch (_: Exception) {
            JSONObject()
        }
        return when (uri) {
            "/api/add" -> {
                val urls = d.optJSONArray("urls")?.let { a -> (0 until a.length()).map { a.getString(it) } }
                    ?: emptyList()
                val opts = JSONObject()
                for (k in OPT_KEYS) {
                    if (d.has(k) && !d.isNull(k)) opts.put(k, d.get(k))
                }
                json(
                    engine.add(
                        urls, d.optString("mode", "video"), d.optString("quality", "best"),
                        d.optString("afmt", "mp3"), d.optString("bitrate", "192"),
                        d.optString("outdir").takeIf { it.isNotEmpty() }, opts
                    )
                )
            }
            "/api/preview" -> {
                val urls = d.optJSONArray("urls")?.let { a -> (0 until a.length()).map { a.getString(it) } }
                    ?: emptyList()
                json(JSONObject().put("items", JSONArray(Preview.run(engine, urls))))
            }
            "/api/analyze" -> json(Analyze.run(engine, d.getString("url")))
            "/api/search" -> json(JSONObject().put("items", JSONArray(searchYouTube(d.optString("q")))))
            "/api/import" -> {
                val content = d.optString("content")
                val parsed = parseImportList(content)
                val urls = parsed.first
                val opts = JSONObject()
                for (k in OPT_KEYS) {
                    if (d.has(k) && !d.isNull(k)) opts.put(k, d.get(k))
                }
                val r = if (urls.isNotEmpty()) engine.add(
                    urls, d.optString("mode", "video"), d.optString("quality", "best"),
                    d.optString("afmt", "mp3"), d.optString("bitrate", "192"),
                    d.optString("outdir").takeIf { it.isNotEmpty() }, opts
                ) else JSONObject().apply {
                    put("added", JSONArray()); put("errors", JSONArray()); put("skipped", JSONArray())
                }
                json(JSONObject().apply {
                    put("total", parsed.second.length())
                    put("queued", r.getJSONArray("added").length())
                    put("invalid", (0 until parsed.second.length()).count {
                        parsed.second.getJSONObject(it).getString("status") == "invalid"
                    })
                    put("results", parsed.second)
                    put("errors", r.getJSONArray("errors"))
                    put("skipped", r.getJSONArray("skipped"))
                })
            }
            "/api/cancel" -> { engine.cancel(if (d.has("id")) d.getLong("id") else null); json(JSONObject()) }
            "/api/pause" -> { engine.pause(d.getLong("id")); json(JSONObject()) }
            "/api/resume" -> { engine.resume(d.getLong("id")); json(JSONObject()) }
            "/api/retry" -> { engine.retry(d.getLong("id")); json(JSONObject()) }
            "/api/clear" -> { engine.clearFinished(); json(JSONObject()) }
            "/api/history/clear" -> { engine.store.clearHistory(); json(JSONObject()) }
            "/api/subs/add" -> json(
                engine.subscriptions.add(
                    d.getString("url"), d.optLong("interval", 3600),
                    d.optString("mode", "video"), d.optString("quality", "best"), d.optString("afmt", "mp3")
                )
            )
            "/api/subs/remove" -> { engine.subscriptions.remove(d.getLong("id")); json(JSONObject()) }
            "/api/subs/check" -> {
                val row = engine.store.subGet(d.getLong("id"))
                json(JSONObject().put("new", if (row != null) engine.subscriptions.check(row) else JSONArray()))
            }
            "/api/media-refresh" -> {
                val kind = d.getString("kind").lowercase()
                val p = app.getSharedPreferences("tuneget", 0)
                json(MediaRefresh.refresh(kind, p.getString("${kind}_url", "") ?: "", p.getString("${kind}_token", "") ?: ""))
            }
            "/api/open-folder" -> { openFolder(d.optString("path")); json(JSONObject()) }
            "/api/cookies/import" -> json(engine.importCookies(d.optString("text")))
            "/api/settings" -> json(engine.applySettings(d))
            "/api/selftest" -> { selftest.start(); json(JSONObject()) }
            "/api/update/download" -> { app.updater.download(); json(app.updater.statusJson()) }
            "/api/update/open" -> { app.updater.openInstaller(); json(app.updater.statusJson()) }
            "/api/ytdlp/update" -> { engine.startYtdlpUpdate(); json(engine.ytdlpState) }
            "/api/sponsorblock/check" -> {
                val vid = (d.optString("video_id").trim()).ifEmpty {
                    val url = d.optString("url")
                    Regex("(?:v=|youtu\\.be/|shorts/)([A-Za-z0-9_-]{11})").find(url)
                        ?.groupValues?.get(1) ?: url
                }
                json(engine.sponsorblockCheck(vid))
            }
            else -> err(Response.Status.NOT_FOUND, "not found")
        }
    }

    private fun openFolder(path: String) {
        // Best effort: bring the app forward and open the system Downloads view.
        try {
            val i = android.content.Intent(android.content.Intent.ACTION_VIEW).apply {
                data = android.net.Uri.parse("content://com.android.externalstorage.documents/root/primary")
                addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            app.startActivity(i)
        } catch (_: Exception) {
        }
    }

    private fun diagnostics(): JSONObject {
        val version = engine.ytdlpVersion()
        val sb = try { engine.sponsorblockCheck("jNQXAC9IVRw") } catch (_: Exception) { null }
        return JSONObject().apply {
            put("yt_dlp", version)
            put("ffmpeg", FFmpegBin.path(app) != null)
            put("node", false)
            put("spotdl", "built-in (android)")
            put("nvenc", false)
            put("vaapi", false)
            // 1.0.5 desktop parity
            put("aria2c", false)
            put("aria2c_version", "")
            put("sponsorblock", sb?.optBoolean("reachable") ?: false)
            put("player_clients", JSONArray(engine.clientChain().map { it ?: "default" }))
            put("ytdlp_latest", JSONObject.NULL)
            put("ytdlp_update", false)
        }
    }

    private fun searchYouTube(q: String): List<JSONObject> {
        val r = engine.dumpJson("ytsearch12:$q", flat = true)
        val entries = r.optJSONArray("entries") ?: return emptyList()
        return (0 until entries.length()).mapNotNull { i ->
            val e = entries.getJSONObject(i)
            val id = e.optString("id")
            val url = e.optString("url").ifEmpty {
                if (id.isNotEmpty()) "https://www.youtube.com/watch?v=$id" else ""
            }
            if (url.isEmpty()) null
            else JSONObject().apply {
                put("title", e.optString("title"))
                put("url", url)
                put("duration", if (e.has("duration") && !e.isNull("duration")) e.getDouble("duration") else JSONObject.NULL)
                put("channel", e.optString("channel").ifEmpty { e.optString("uploader") })
            }
        }
    }

    companion object {
        /** Per-download option keys forwarded from the web UI to the engine (1.0.5 set). */
        val OPT_KEYS = listOf(
            "format_id", "subs", "split_chapters", "ratelimit_kbps", "run_at", "force",
            "playlist_items", "min_duration", "max_duration", "title_filter",
            "sections", "video_password", "username", "password", "extra_args",
            "fps", "format_sort", "container", "sponsorblock", "sb_cats",
            "downloader", "concurrent_fragments", "write_meta", "name_template",
            "date_after", "date_before", "max_downloads", "break_on_existing", "template",
            "remove_chapters", "recode_video", "remux_video", "sub_auto", "sub_format", "netrc", "twofactor", "wait_for_video", "min_views", "max_age_limit"
        )

        fun parseImportList(text: String): Pair<List<String>, JSONArray> {
            val res = JSONArray()
            val urls = ArrayList<String>()
            text.lines().forEachIndexed { i, raw ->
                val v = raw.trim()
                if (v.isEmpty() || v.startsWith("#")) return@forEachIndexed
                if (v.startsWith("http://") || v.startsWith("https://")) {
                    urls.add(v)
                    res.put(JSONObject().put("line", i + 1).put("url", v).put("status", "queued"))
                } else {
                    res.put(
                        JSONObject().put("line", i + 1).put("status", "invalid")
                            .put("message", "Expected an http:// or https:// link")
                    )
                }
            }
            return urls to res
        }
    }
}
