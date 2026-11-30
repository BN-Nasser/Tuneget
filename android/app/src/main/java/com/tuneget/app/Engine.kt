package com.tuneget.app

import android.os.Environment
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLException
import com.yausername.youtubedl_android.YoutubeDLRequest
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread

/**
 * Kotlin port of the desktop core.py (v1.0.5): same job model, queue, pause/resume/cancel/retry,
 * scheduler, history skipping and option building, driven by yt-dlp on-device.
 *
 * 1.0.5 parity: player-client fallback chain (android first, then default, then cookies),
 * plain-language errors with a fix for every failure mode, automatic retry of transient
 * network errors, SponsorBlock, concurrent fragments, container/fps/format-sort choices,
 * playlist items + filters, download sections, write-meta, video password/auth,
 * filename templates, extra yt-dlp options (blocklisted), sleep interval, yt-dlp update.
 *
 * Skipped on Android (see report): aria2c (no binary on device; native fragments instead),
 * load-aware queueing (phone schedulers differ), cookies-from-browser (Chrome's cookie
 * database is app-private on non-rooted Android — the cookies.txt file path works).
 */
class Engine(private val app: App, workers: Int = 3) {

    companion object {
        val VIDEO_QUALITIES = listOf("best", "2160", "1440", "1080", "720", "480", "360", "240")
        val AUDIO_FORMATS = listOf("mp3", "m4a", "opus", "best")
        val AUDIO_BITRATES = listOf("320", "256", "192", "128")

        /** Player-client fallback chain, proven by Rukn 1.1.12: the default (web-family)
         *  clients get "Sign in to confirm you're not a bot" on many networks, while
         *  the android client still returns formats. null = yt-dlp's default clients. */
        val CLIENT_CHAIN: List<String?> = listOf("android", null)

        val SB_DEFAULT_CATS = listOf("sponsor", "intro", "outro", "selfpromo", "interaction")
        val SB_ALL_CATS = listOf(
            "sponsor", "intro", "outro", "interaction", "selfpromo", "music_offtopic",
            "preview", "filler", "nonmusic", "poi_highlight", "poi_interaction", "hook",
            "event", "exclusive_access"
        )
        val SPONSORBLOCK_MODES = listOf("off", "mark", "remove", "chapter")
        val DOWNLOADERS = listOf("auto", "native")  // no aria2c binary on Android
        val CONTAINERS = listOf("mp4", "mkv", "webm")
        val NAME_TEMPLATES = mapOf(
            "title" to "%(title)s.%(ext)s",
            "title_id" to "%(title)s [%(id)s].%(ext)s",
            "uploader_title" to "%(uploader)s - %(title)s.%(ext)s",
            "date_title" to "%(upload_date)s - %(title)s.%(ext)s"
        )
        val BLOCKED_EXTRA_KEYS = setOf(
            "progress_hooks", "logger", "outtmpl", "quiet", "no_warnings", "noprogress",
            "extractor_args", "cookiefile", "cookiesfrombrowser"
        )

        private val ids = AtomicLong(1)

        fun clean(s: String?): String =
            (s ?: "").replace(Regex("[\\\\/:*?\"<>|]+"), "_").trim(' ', '.').take(120)
                .ifEmpty { "untitled" }

        fun sizeLabel(n: Long): String {
            if (n <= 0) return "size unknown"
            var v = n.toDouble()
            for (u in listOf("B", "KB", "MB", "GB")) {
                if (v < 1024 || u == "GB") return "%.1f %s".format(v, u)
                v /= 1024
            }
            return "$n B"
        }

        fun isBotCheck(msg: String): Boolean {
            val low = msg.lowercase().replace("error: ", " ")
            return ("sign in" in low && "bot" in low) || "confirm you" in low || "not a bot" in low
        }

        fun isTransient(msg: String): Boolean {
            val low = msg.lowercase()
            return listOf(
                "timed out", "timeout", "connection reset", "connection aborted",
                "network is unreachable", "temporary failure", "http error 429",
                "http error 500", "http error 502", "http error 503", "http error 504",
                "urlopen error", "name resolution", "resolve", "broken pipe", "remote end closed"
            ).any { it in low }
        }

        /** Plain-language cause + fix for every failure mode. Never a dead end. */
        fun explainError(e: Exception): String {
            val raw = ((e as? YoutubeDLException)?.message ?: e.message ?: e.toString())
                .replace("ERROR: ", "")
            val m = raw.split(Regex("\\s+")).joinToString(" ").take(300)
            val low = m.lowercase()
            return when {
                isBotCheck(m) -> m + " | FIX: YouTube asked this device to prove it is not a bot. " +
                        "Add a cookies.txt file in Settings (export it from your browser while logged in to YouTube), then try again."
                "private" in low -> m + " | FIX: this video or playlist is private. Sign in with cookies that can see it."
                "unavailable" in low || "removed" in low || "deleted" in low ->
                    m + " | FIX: YouTube removed this video, or it is not available in your country."
                "age" in low && ("confirm" in low || "restricted" in low) ->
                    m + " | FIX: age-restricted video. Use a cookies.txt file from a logged-in browser."
                "requested format" in low || "format is not available" in low ->
                    m + " | FIX: that exact format is gone. Retry without a format id, or pick a lower quality."
                "no match found" in low ->
                    m + " | FIX: Spotify songs are fetched from YouTube, so the same bot check applies. Use cookies, or try another track."
                "ffmpeg" in low -> m + " | FIX: ffmpeg is missing or failed. Reinstall the app."
                "sponsorblock" in low ->
                    m + " | FIX: the SponsorBlock service did not answer. Check your connection, or set SponsorBlock to off."
                isTransient(m) -> m + " | FIX: a network hiccup. Tuneget+ already retried; try again in a minute."
                "urlopen" in low || "resolve" in low || "network" in low ->
                    m + " | FIX: no internet connection, or a firewall is blocking YouTube."
                "permission" in low || "denied" in low ->
                    m + " | FIX: cannot write to the output folder. Pick another folder."
                "disk" in low || "no space" in low ->
                    m + " | FIX: the disk is full. Free space or pick another output folder."
                else -> m
            }
        }

        /** SponsorBlock yt-dlp options for a mode + category list (validated against SB_ALL_CATS). */
        fun sponsorBlockArgs(mode: String, cats: List<String>): List<Pair<String, String?>> {
            val valid = cats.filter { it in SB_ALL_CATS }.ifEmpty { SB_DEFAULT_CATS }
            val joined = valid.joinToString(",")
            return when (mode) {
                "mark" -> listOf("--sponsorblock-mark" to joined)
                "remove" -> listOf("--sponsorblock-remove" to joined)
                "chapter" -> listOf(
                    "--sponsorblock-chapter" to null,
                    "--sponsorblock-mark" to joined
                )
                else -> emptyList()
            }
        }

        /** "1:30-5:00" / "90-300" / "1:00:00-inf" -> (startSec, endSec); null when malformed. */
        fun parseSection(s: String): Pair<Double, Double>? {
            val parts = s.split("-", limit = 2)
            if (parts.size != 2) return null
            fun secs(v: String): Double? {
                val t = v.trim()
                if (t.isEmpty() || t == "inf") return Double.POSITIVE_INFINITY
                val p = t.split(":").map { it.toDoubleOrNull() ?: return null }
                var r = 0.0
                for (x in p) r = r * 60 + x
                return r
            }
            val a = secs(parts[0]) ?: return null
            val b = secs(parts[1]) ?: return null
            if (a.isInfinite() || b <= a) return null
            return a to b
        }

        /** Extra yt-dlp options as JSON: drop dangerous keys, keep string/number/bool values. */
        fun extraArgsToOptions(extra: JSONObject): List<Pair<String, String?>> {
            val out = ArrayList<Pair<String, String?>>()
            val keys = extra.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                if (k in BLOCKED_EXTRA_KEYS) continue
                val flag = "--" + k.replace('_', '-')
                when (val v = extra.opt(k)) {
                    is String -> if (v.isNotEmpty()) out.add(flag to v)
                    is Number -> out.add(flag to v.toString())
                    is Boolean -> if (v) out.add(flag to null)
                    else -> { /* skip objects/arrays */ }
                }
            }
            return out
        }
    }

    enum class State { queued, scheduled, paused, downloading, processing, done, error, cancelled }

    class Job(
        val url: String,
        val title: String,
        val mode: String,
        val quality: String,
        val afmt: String,
        val bitrate: String,
        val outdir: String,
        val group: String? = null,
        val meta: JSONObject? = null,           // spotify track info (spotdl replacement)
        val opts: JSONObject = JSONObject()     // format_id, subs[], split_chapters, ratelimit_kbps, run_at, ...
    ) {
        val id: Long = ids.getAndIncrement()
        @Volatile var state: State = State.queued
        @Volatile var pct: Double = 0.0
        @Volatile var speed: Double = 0.0
        @Volatile var eta: Long = -1
        @Volatile var started: Long = 0
        @Volatile var finished: Long = 0
        @Volatile var size: Long = 0
        @Volatile var error: String = ""
        @Volatile var file: String = ""
        @Volatile var cancel: Boolean = false
        @Volatile var paused: Boolean = false
        @Volatile var processId: String? = null
        @Volatile var exportedPath: String? = null
        @Volatile var outFileHint: String? = null
        @Volatile var attempts: Int = 0
        @Volatile var client: String = ""

        fun view(): JSONObject {
            val el = if (started > 0) ((if (finished > 0) finished else System.currentTimeMillis()) - started) / 1000 else JSONObject.NULL
            return JSONObject().apply {
                put("id", id); put("title", title)
                put("group", group ?: JSONObject.NULL)
                put("state", state.name)
                put("pct", Math.round(pct * 10) / 10.0)
                put("speed", speed.toLong())
                put("eta", if (eta >= 0) eta else JSONObject.NULL)
                put("elapsed", el)
                put("size", size)
                put("error", error)
                put("file", exportedPath ?: file)
                put("mode", mode)
                put("run_at", if (opts.has("run_at")) opts.getDouble("run_at") else JSONObject.NULL)
                put("format_id", if (opts.has("format_id")) opts.getString("format_id") else JSONObject.NULL)
                put("client", client)
                put("attempts", attempts)
            }
        }

        fun spec(): JSONObject = JSONObject().apply {
            put("url", url); put("title", title); put("mode", mode); put("quality", quality)
            put("afmt", afmt); put("bitrate", bitrate); put("outdir", outdir)
            put("group", group ?: JSONObject.NULL); put("opts", opts)
            if (meta != null) put("meta", meta)
        }

        companion object {
            fun fromSpec(s: JSONObject): Job = Job(
                s.getString("url"), s.getString("title"), s.getString("mode"),
                s.getString("quality"), s.getString("afmt"), s.getString("bitrate"),
                s.getString("outdir"), if (s.isNull("group")) null else s.getString("group"),
                if (s.has("meta") && !s.isNull("meta")) s.getJSONObject("meta") else null,
                s.optJSONObject("opts") ?: JSONObject()
            )
        }
    }

    val jobs = ArrayList<Job>()
    private val lock = Object()
    private val q = LinkedBlockingQueue<Job>()
    val store: Store = app.store
    @Volatile var listener: (() -> Unit)? = null
    val subscriptions = Subscriptions(this)

    /** yt-dlp self-update state (mirrors the desktop YTDLP_STATE shape). */
    @Volatile var ytdlpState: JSONObject = JSONObject().apply {
        put("state", "idle"); put("message", "")
    }

    init {
        repeat(workers) { thread(isDaemon = true, name = "tg-worker-$it") { workLoop() } }
        thread(isDaemon = true, name = "tg-scheduler") { schedulerLoop() }
        // restore unfinished queue from last session
        store.loadQueue().forEach { spec ->
            try {
                enqueue(Job.fromSpec(spec))
            } catch (_: Exception) {
            }
        }
    }

    fun defaultOutdir(): String {
        val d = File(app.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "Tuneget+")
        d.mkdirs()
        return d.absolutePath
    }

    private fun notifyChanged() {
        try { listener?.invoke() } catch (_: Exception) {}
    }

    // ---------- queue bookkeeping ----------

    private fun enqueue(j: Job) {
        synchronized(lock) { jobs.add(j) }
        val runAt = j.opts.optDouble("run_at", 0.0)
        if (runAt > System.currentTimeMillis() / 1000.0) {
            j.state = State.scheduled
        } else {
            q.put(j)
        }
        persist()
        notifyChanged()
    }

    private fun persist() {
        val specs = synchronized(lock) {
            jobs.filter { it.state in listOf(State.queued, State.scheduled, State.paused, State.downloading) }
                .map { it.id to it.spec().toString() }
        }
        store.saveQueue(specs)
    }

    private fun schedulerLoop() {
        while (true) {
            Thread.sleep(1000)
            val now = System.currentTimeMillis() / 1000.0
            val due = synchronized(lock) {
                jobs.filter { it.state == State.scheduled && it.opts.optDouble("run_at", 0.0) <= now }
            }
            due.forEach { it.state = State.queued; q.put(it) }
            if (due.isNotEmpty()) { persist(); notifyChanged() }
        }
    }

    // ---------- expanding links into jobs ----------

    fun add(
        urls: List<String>, mode: String, quality: String, afmt: String, bitrate: String,
        outdir: String?, opts: JSONObject
    ): JSONObject {
        val out = outdir?.takeIf { it.isNotBlank() } ?: defaultOutdir()
        File(out).mkdirs()
        val added = JSONArray()
        val errors = JSONArray()
        val skipped = JSONArray()
        urls.map { it.trim() }.filter { it.isNotEmpty() }.forEach { url ->
            try {
                if (settingsSkipKnown() && !opts.optBoolean("force") && store.inHistory(url)) {
                    skipped.put(url)
                    return@forEach
                }
                expand(url, mode, quality, afmt, bitrate, out, opts).forEach { j ->
                    enqueue(j)
                    added.put(j.id)
                }
            } catch (e: Exception) {
                errors.put(JSONObject().apply {
                    put("url", url)
                    put("error", explainError(e))
                })
            }
        }
        return JSONObject().apply { put("added", added); put("errors", errors); put("skipped", skipped) }
    }

    private fun expand(
        url: String, mode: String, quality: String, afmt: String, bitrate: String,
        outdir: String, opts: JSONObject
    ): List<Job> {
        if (Spotify.isSpotify(url)) {
            val info = Spotify.read(url)
            val songs = info.getJSONArray("songs")
            if (songs.length() == 0) throw RuntimeException("No tracks found (private or unavailable Spotify link)")
            val name = info.getString("name")
            val multi = info.getString("kind") != "track"
            val sub = if (multi) File(outdir, clean(name)).absolutePath else outdir
            val cover = info.optString("cover")
            return (0 until songs.length()).map { i ->
                val t = songs.getJSONObject(i)
                t.put("cover", t.optString("cover").ifEmpty { cover })
                Job(
                    "spotdl", "${t.getString("artist")} - ${t.getString("name")}",
                    "audio", quality, afmt, bitrate, sub,
                    group = if (multi) "Spotify: $name" else null, meta = t, opts = opts
                )
            }
        }
        val info = dumpJson(url, flat = true, extra = opts)
        val entries = info.optJSONArray("entries")
        if (info.optString("_type") == "playlist" || entries != null) {
            val es = (0 until (entries?.length() ?: 0)).map { entries!!.getJSONObject(it) }
                .filter { it.optString("id").isNotEmpty() || it.optString("url").isNotEmpty() }
                .filter { playlistEntryKept(it, opts) }
            if (es.isEmpty()) throw RuntimeException("Playlist is empty, private, or nothing matches the filters")
            val name = info.optString("title").ifEmpty { "Playlist" }
            val sub = File(outdir, clean(name)).absolutePath
            return es.mapIndexed { i, e ->
                var u = e.optString("url").ifEmpty { e.optString("webpage_url") }
                if (!u.startsWith("http")) u = "https://www.youtube.com/watch?v=" + e.getString("id")
                Job(
                    u, "%02d. %s".format(i + 1, e.optString("title").ifEmpty { e.optString("id") }),
                    mode, quality, afmt, bitrate, sub, group = "Playlist: $name", opts = opts
                )
            }
        }
        return listOf(
            Job(
                info.optString("webpage_url").ifEmpty { url },
                info.optString("title").ifEmpty { url },
                mode, quality, afmt, bitrate, outdir, opts = opts
            )
        )
    }

    /** Playlist filters from the 1.0.5 desktop app (min/max duration in seconds, title contains). */
    private fun playlistEntryKept(e: JSONObject, opts: JSONObject): Boolean {
        if (opts.has("min_duration") && !opts.isNull("min_duration")) {
            val d = e.optDouble("duration", -1.0)
            if (d >= 0 && d < opts.optDouble("min_duration")) return false
        }
        if (opts.has("max_duration") && !opts.isNull("max_duration")) {
            val d = e.optDouble("duration", -1.0)
            if (d >= 0 && d > opts.optDouble("max_duration")) return false
        }
        val tf = opts.optString("title_filter").trim()
        if (tf.isNotEmpty()) {
            val t = e.optString("title")
            if (!t.contains(tf, ignoreCase = true)) return false
        }
        return true
    }

    // ---------- yt-dlp invocation ----------

    private fun baseRequest(url: String, client: String? = null): YoutubeDLRequest {
        val r = YoutubeDLRequest(url)
        r.addOption("--no-warnings")
        r.addOption("--retries", "10")
        r.addOption("--fragment-retries", "10")
        r.addOption("--socket-timeout", "30")
        r.addOption("--retry-sleep", "http:5")
        r.addOption("--retry-sleep", "fragment:5")
        r.addOption("--retry-sleep", "file_access:5")
        val si = settingsSleepInterval()
        if (si > 0) {
            r.addOption("--sleep-interval", si.toString())
            r.addOption("--max-sleep-interval", maxOf(5, si * 5).toString())
        }
        if (client != null) r.addOption("--extractor-args", "youtube:player_client=$client")
        val cookiesFile = settingsCookiesFile()
        if (!cookiesFile.isNullOrEmpty()) r.addOption("--cookies", cookiesFile)
        val cookiesBrowser = settingsCookiesBrowser()
        if (!cookiesBrowser.isNullOrEmpty()) r.addOption("--cookies-from-browser", cookiesBrowser)
        FFmpegBin.path(app)?.let { r.addOption("--ffmpeg-location", it) }
        return r
    }

    /** -J JSON dump for a link (flat for playlists unless flat=false requested), over the client chain. */
    fun dumpJson(url: String, flat: Boolean): JSONObject = dumpJsonWithClient(url, flat).first

    fun dumpJson(url: String, flat: Boolean, extra: JSONObject): JSONObject =
        dumpJsonWithClient(url, flat, extra).first

    fun dumpJsonWithClient(url: String, flat: Boolean, extra: JSONObject = JSONObject()): Pair<JSONObject, String> {
        var last: Exception? = null
        for (client in CLIENT_CHAIN) {
            try {
                val r = baseRequest(url, client)
                r.addOption("--dump-single-json")
                r.addOption("--skip-download")
                if (flat) r.addOption("--flat-playlist")
                val pi = extra.optString("playlist_items").trim()
                if (pi.isNotEmpty()) r.addOption("--playlist-items", pi)
                val resp = YoutubeDL.getInstance().execute(r)
                return JSONObject(resp.out) to (client ?: "default")
            } catch (e: Exception) {
                if (last != null) throw pickError(last, e)
                last = e
            }
        }
        throw last!!
    }

    /** Both client attempts failed: surface the most actionable error (bot-check wins). */
    private fun pickError(e1: Exception, e2: Exception): Exception {
        val m1 = (e1 as? YoutubeDLException)?.message ?: e1.message ?: ""
        val m2 = (e2 as? YoutubeDLException)?.message ?: e2.message ?: ""
        return if (isBotCheck(m1) && !isBotCheck(m2)) e1 else e2
    }

    private fun outTemplate(outdir: String, chapter: Boolean = false): String {
        var tpl = settingsNameTemplate().ifEmpty { NAME_TEMPLATES.getValue("title") }
        if ("%(ext)s" !in tpl) tpl += ".%(ext)s"
        if (chapter && "%(title)s" in tpl) {
            tpl = tpl.replaceFirst("%(title)s", "%(title)s - %(section_number)02d %(section_title)s")
        }
        return File(outdir, tpl).absolutePath
    }

    private fun addCommonDownloadOptions(r: YoutubeDLRequest, j: Job) {
        val rl = j.opts.optInt("ratelimit_kbps", 0).takeIf { it > 0 } ?: settingsRateLimit()
        if (rl > 0) r.addOption("--limit-rate", "${rl}K")
        // SponsorBlock (1.0.5)
        val sbMode = j.opts.optString("sponsorblock").ifEmpty { settingsSponsorBlock() }
        val sbCats = when {
            j.opts.has("sb_cats") && !j.opts.isNull("sb_cats") -> {
                val a = j.opts.optJSONArray("sb_cats")
                (0 until (a?.length() ?: 0)).map { a!!.getString(it) }
            }
            else -> settingsSbCats()
        }
        for ((k, v) in sponsorBlockArgs(sbMode, sbCats)) {
            if (v == null) r.addOption(k) else r.addOption(k, v)
        }
        // concurrent fragments (native downloader; no aria2c binary on Android)
        val cf = j.opts.optInt("concurrent_fragments", 0).takeIf { it > 0 } ?: settingsConcurrentFragments()
        if (cf > 0) r.addOption("--concurrent-fragments", cf.toString())
        // extra yt-dlp options (power users), blocklisted keys dropped
        val extra = j.opts.optJSONObject("extra_args")
        if (extra != null) {
            for ((k, v) in extraArgsToOptions(extra)) {
                if (v == null) r.addOption(k) else r.addOption(k, v)
            }
        }
        // video password / auth (per-run only, never persisted)
        j.opts.optString("video_password").takeIf { it.isNotEmpty() }?.let { r.addOption("--video-password", it) }
        j.opts.optString("username").takeIf { it.isNotEmpty() }?.let { r.addOption("--username", it) }
        j.opts.optString("password").takeIf { it.isNotEmpty() }?.let { r.addOption("--password", it) }
        // download sections (time ranges)
        val secs = j.opts.optJSONArray("sections")
        if (secs != null) {
            for (i in 0 until secs.length()) {
                val s = secs.optString(i).trim()
                if (parseSection(s) != null) r.addOption("--download-sections", "*$s")
            }
        }
        if (j.opts.optBoolean("write_meta") || settingsWriteMeta()) {
            r.addOption("--write-info-json")
            r.addOption("--write-description")
            r.addOption("--write-thumbnail")
        }
    }

    private fun buildRequest(j: Job, client: String?): YoutubeDLRequest {
        val r = baseRequest(j.url, client)
        File(j.outdir).mkdirs()
        r.addOption("-o", outTemplate(j.outdir))
        r.addOption("--no-playlist")
        r.addOption("-c")
        r.addOption("--newline")
        r.addOption(
            "--progress-template",
            "download:[tg]|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
        )
        addCommonDownloadOptions(r, j)

        val fid = j.opts.optString("format_id").takeIf { it.isNotEmpty() }
        val container = j.opts.optString("container").ifEmpty { settingsContainer() }
        val fps = j.opts.optInt("fps", 0).takeIf { it > 0 }
        val fpsS = if (fps != null) "[fps<=$fps]" else ""
        val fs = j.opts.optString("format_sort").ifEmpty { settingsFormatSort() }
        if (fs.isNotEmpty()) r.addOption("--format-sort", fs)
        if (j.mode == "audio") {
            r.addOption("-f", "bestaudio/best")
            r.addOption("-x")
            if (j.afmt != "best") {
                r.addOption("--audio-format", j.afmt)
                if (j.afmt == "mp3") r.addOption("--audio-quality", "${j.bitrate}K")
            }
        } else {
            val h = if (j.quality == "best") "" else "[height<=${j.quality}]"
            val f = if (fid != null) "$fid+ba/$fid/b" else "bv*$h$fpsS+ba/b$h$fpsS/b"
            r.addOption("-f", f)
            r.addOption("--merge-output-format", container)
        }
        if (settingsEmbed()) {
            r.addOption("--embed-metadata")
            if (settingsChapters()) r.addOption("--embed-chapters")
            if (j.mode == "audio" && j.afmt in listOf("mp3", "m4a", "opus")) {
                r.addOption("--write-thumbnail")
                r.addOption("--embed-thumbnail")
            }
        }
        val subs = j.opts.optJSONArray("subs")
        if (subs != null && subs.length() > 0) {
            val langs = (0 until subs.length()).joinToString(",") { subs.getString(it) }
            r.addOption("--write-subs")
            r.addOption("--write-auto-subs")
            r.addOption("--sub-langs", langs)
            if (j.mode == "video") r.addOption("--embed-subs")
        }
        if (j.opts.optBoolean("split_chapters")) {
            r.addOption("--split-chapters")
            r.addOption("-o", "chapter:" + outTemplate(j.outdir, chapter = true))
        }
        return r
    }

    private fun buildSpotifyRequest(j: Job, ytUrl: String, client: String?): YoutubeDLRequest {
        val t = j.meta!!
        val r = baseRequest(ytUrl, client)
        File(j.outdir).mkdirs()
        val base = clean("${t.getString("artist")} - ${t.getString("name")}")
        r.addOption("-o", File(j.outdir, "$base.%(ext)s").absolutePath)
        r.addOption("-f", "bestaudio/best")
        r.addOption("-x")
        val fmt = if (j.afmt == "best") "mp3" else j.afmt
        r.addOption("--audio-format", fmt)
        if (fmt == "mp3") r.addOption("--audio-quality", "${j.bitrate}K")
        r.addOption("--no-playlist")
        r.addOption("-c")
        r.addOption("--newline")
        r.addOption(
            "--progress-template",
            "download:[tg]|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
        )
        addCommonDownloadOptions(r, j)
        return r
    }

    // ---------- worker ----------

    private fun workLoop() {
        while (true) {
            val j = q.take()
            if (j.cancel || j.state in listOf(State.cancelled, State.paused)) continue
            try {
                runJob(j)
            } catch (e: PausedException) {
                j.state = State.paused
            } catch (e: CancelledException) {
                j.state = State.cancelled
            } catch (e: Exception) {
                // Transient network hiccup: retry automatically (up to 3 attempts, 10s apart).
                if (isTransient((e as? YoutubeDLException)?.message ?: e.message ?: "") && j.attempts < 3) {
                    j.attempts += 1
                    j.state = State.queued
                    j.error = ""
                    thread(isDaemon = true, name = "tg-retry-${j.id}") {
                        try {
                            Thread.sleep(10_000)
                            if (!j.cancel && j.state == State.queued) q.put(j)
                        } catch (_: Exception) {
                        }
                    }
                    persist()
                    notifyChanged()
                    continue
                }
                j.state = State.error
                j.error = explainError(e)
            }
            j.finished = System.currentTimeMillis()
            if (j.state == State.done) {
                finishJob(j)
            }
            persist()
            notifyChanged()
        }
    }

    private class PausedException : Exception()
    private class CancelledException : Exception()

    private fun checkControl(j: Job) {
        if (j.cancel) throw CancelledException()
        if (j.paused) throw PausedException()
    }

    private fun runJob(j: Job) {
        if (j.started == 0L) j.started = System.currentTimeMillis()
        j.state = State.downloading
        notifyChanged()
        if (j.meta != null) {
            runSpotifyJob(j)
            return
        }
        j.attempts += 1
        val pid = "tg${j.id}"
        j.processId = pid
        var last: Exception? = null
        for (client in CLIENT_CHAIN) {
            try {
                val req = buildRequest(j, client)
                YoutubeDL.getInstance().execute(req, pid) { progress, _, line ->
                    handleProgressLine(j, line, progress)
                }
                checkControl(j)
                resolveOutFile(j)
                j.state = State.done
                j.client = client ?: "default"
                j.pct = 100.0
                j.eta = 0
                return
            } catch (e: Exception) {
                checkControl(j)  // honour pause/cancel that destroyed the process
                if (last != null) throw pickError(last, e)
                last = e
            }
        }
        throw last!!
    }

    private fun runSpotifyJob(j: Job) {
        val t = j.meta!!
        val query = "${t.getString("artist")} - ${t.getString("name")}"
        // find a matching YouTube video (what spotdl does, simplified), over the client chain
        val (found, searchClient) = dumpJsonWithClient("ytsearch1:$query", flat = true)
        val entries = found.optJSONArray("entries")
        checkControl(j)
        if (entries == null || entries.length() == 0) throw RuntimeException("No YouTube match for: $query")
        val e0 = entries.getJSONObject(0)
        var ytUrl = e0.optString("url")
        if (!ytUrl.startsWith("http")) ytUrl = "https://www.youtube.com/watch?v=" + e0.getString("id")

        j.attempts += 1
        val pid = "tg${j.id}"
        j.processId = pid
        var last: Exception? = null
        for (client in CLIENT_CHAIN) {
            try {
                val req = buildSpotifyRequest(j, ytUrl, client)
                YoutubeDL.getInstance().execute(req, pid) { progress, _, line ->
                    handleProgressLine(j, line, progress)
                }
                checkControl(j)
                resolveOutFile(j)
                j.state = State.processing
                j.client = client ?: "default"
                notifyChanged()
                Spotify.tag(app, j)  // proper title/artist/cover tags, best effort
                j.state = State.done
                j.pct = 100.0
                j.eta = 0
                return
            } catch (e: Exception) {
                checkControl(j)
                if (last != null) throw pickError(last, e)
                last = e
            }
        }
        throw last!!
    }

    /** Parse our [tg] progress-template lines; fall back to the library's parsed percent. */
    private fun handleProgressLine(j: Job, line: String, libProgress: Float) {
        if (j.cancel || j.paused) {
            j.processId?.let { id ->
                try { YoutubeDL.getInstance().destroyProcessById(id) } catch (_: Exception) {}
            }
            return
        }
        if (line.startsWith("[tg]")) {
            val p = line.removePrefix("[tg]").split("|")
            if (p.size >= 6) {
                val dl = p[1].toDoubleOrNull() ?: 0.0
                var tot = p[2].toDoubleOrNull() ?: 0.0
                if (tot <= 0) tot = p[3].toDoubleOrNull() ?: 0.0
                if (tot > 0) {
                    j.pct = minOf(99.0, dl * 100.0 / tot)
                    j.size = tot.toLong()
                } else if (libProgress > 0) {
                    j.pct = minOf(99.0, libProgress.toDouble())
                }
                j.speed = p[4].toDoubleOrNull() ?: 0.0
                j.eta = p[5].toDoubleOrNull()?.toLong() ?: -1
                j.state = State.downloading
            }
        } else {
            // useful non-template lines: final destinations
            when {
                line.contains("Merging formats into") ->
                    j.outFileHint = line.substringAfter("Merging formats into").trim().trim('"')
                line.contains("[ExtractAudio] Destination:") ->
                    j.outFileHint = line.substringAfter("[ExtractAudio] Destination:").trim()
                line.contains("[download] Destination:") && j.outFileHint == null ->
                    j.outFileHint = line.substringAfter("[download] Destination:").trim()
                line.startsWith("[download] 100%") -> {
                    j.state = State.processing; j.pct = 99.0; j.eta = 0
                }
            }
        }
        notifyChanged()
    }

    private fun resolveOutFile(j: Job) {
        j.outFileHint?.takeIf { File(it).exists() }?.let {
            j.file = it
            j.size = File(it).length()
            return
        }
        // fallback: newest file in the outdir touched after the job started
        val dir = File(j.outdir)
        val cand = dir.listFiles()?.filter { it.isFile && it.lastModified() >= j.started - 5000 }
            ?.maxByOrNull { it.lastModified() }
        if (cand != null) {
            j.file = cand.absolutePath
            j.size = cand.length()
        }
    }

    /** Export finished file to Downloads/Tuneget+ and record history. */
    private fun finishJob(j: Job) {
        val histUrl = if (j.url == "spotdl") "spotify:${j.title}" else j.url
        var exported = false
        val f = File(j.file)
        if (f.exists()) {
            val rel = File(j.outdir).name.takeIf { File(j.outdir).name != "Tuneget+" }
            MediaStoreExport.export(app, f, rel)?.let { publicPath ->
                exported = true
                j.exportedPath = publicPath
                f.delete()
            }
        }
        store.addHistory(histUrl, j.title, j.exportedPath ?: j.file, j.mode, j.size, exported)
        Notifications.done(app, j)
        mediaRefresh()
    }

    private fun mediaRefresh() {
        val anyActive = synchronized(lock) {
            jobs.any { it.state in listOf(State.queued, State.downloading, State.processing) }
        }
        if (anyActive) return
        for (kind in listOf("jellyfin", "plex")) {
            val base = app.getSharedPreferences("tuneget", 0).getString("${kind}_url", "") ?: ""
            val tok = app.getSharedPreferences("tuneget", 0).getString("${kind}_token", "") ?: ""
            if (base.isNotEmpty() && tok.isNotEmpty()) {
                try { MediaRefresh.refresh(kind, base, tok) } catch (_: Exception) {}
            }
        }
    }

    // ---------- control ----------

    fun snapshot(): List<JSONObject> = synchronized(lock) { jobs.map { it.view() } }

    private fun find(jid: Long): Job? = synchronized(lock) { jobs.firstOrNull { it.id == jid } }

    fun cancel(jid: Long?) {
        synchronized(lock) {
            jobs.filter {
                (jid == null || it.id == jid) && it.state in listOf(
                    State.queued, State.scheduled, State.paused, State.downloading, State.processing
                )
            }
        }.forEach { j ->
            j.cancel = true
            if (j.state !in listOf(State.downloading, State.processing)) j.state = State.cancelled
            j.processId?.let { id -> try { YoutubeDL.getInstance().destroyProcessById(id) } catch (_: Exception) {} }
        }
        persist(); notifyChanged()
    }

    fun pause(jid: Long) {
        find(jid)?.let { j ->
            if (j.meta == null && j.state in listOf(State.queued, State.downloading)) {
                j.paused = true
                if (j.state == State.queued) j.state = State.paused
                j.processId?.let { id -> try { YoutubeDL.getInstance().destroyProcessById(id) } catch (_: Exception) {} }
            }
        }
        persist(); notifyChanged()
    }

    fun resume(jid: Long) {
        find(jid)?.let { j ->
            if (j.state == State.paused) {
                j.paused = false
                j.state = State.queued
                q.put(j)
            }
        }
        persist(); notifyChanged()
    }

    fun retry(jid: Long) {
        find(jid)?.let { j ->
            if (j.state in listOf(State.error, State.cancelled)) {
                j.cancel = false; j.paused = false
                j.state = State.queued; j.pct = 0.0; j.error = ""
                q.put(j)
            }
        }
        persist(); notifyChanged()
    }

    fun clearFinished() {
        synchronized(lock) {
            jobs.removeAll {
                it.state !in listOf(State.queued, State.scheduled, State.paused, State.downloading, State.processing)
            }
        }
        persist(); notifyChanged()
    }

    fun hasActive(): Boolean = synchronized(lock) {
        jobs.any { it.state in listOf(State.queued, State.downloading, State.processing) }
    }

    fun overallProgress(): Pair<Int, Int> = synchronized(lock) {
        val active = jobs.filter { it.state in listOf(State.queued, State.downloading, State.processing) }
        val pct = if (jobs.isEmpty()) 0 else jobs.sumOf { it.pct }.toInt() / jobs.size
        active.size to pct
    }

    // ---------- SponsorBlock ----------

    /** Is the SponsorBlock API reachable, and how many segments does this video have? */
    fun sponsorblockCheck(videoId: String): JSONObject {
        return try {
            val digest = MessageDigest.getInstance("SHA-256")
                .digest(videoId.toByteArray(Charsets.UTF_8))
                .joinToString("") { "%02x".format(it) }
            val url = "https://sponsor.ajay.app/api/skipSegments/${digest.substring(0, 4)}" +
                    "?videoID=$videoId&categories=" + SB_DEFAULT_CATS.joinToString(",")
            val c = URL(url).openConnection() as HttpURLConnection
            c.connectTimeout = 5000
            c.readTimeout = 5000
            c.setRequestProperty("User-Agent", "Tuneget+/${App.VERSION}")
            val code = c.responseCode
            val body = (if (code in 200..299) c.inputStream else c.errorStream)
                ?.bufferedReader()?.readText() ?: ""
            c.disconnect()
            if (code in 200..299) {
                val n = try { JSONArray(body).length() } catch (_: Exception) { 0 }
                JSONObject().apply { put("reachable", true); put("segments", n) }
            } else if (code == 404) {
                JSONObject().apply { put("reachable", true); put("segments", 0) }
            } else {
                JSONObject().apply {
                    put("reachable", false); put("segments", 0)
                    put("error", "SponsorBlock answered HTTP $code")
                }
            }
        } catch (e: Exception) {
            JSONObject().apply {
                put("reachable", false); put("segments", 0)
                put("error", (e.message ?: e.toString()).take(120))
            }
        }
    }

    // ---------- yt-dlp self-update (youtubedl-android bundled binary) ----------

    fun ytdlpVersion(): String = try {
        YoutubeDL.getInstance().version(app) ?: "bundled"
    } catch (_: Exception) {
        "bundled"
    }

    /** Download the newest yt-dlp binary the library offers (runs on a background thread). */
    fun startYtdlpUpdate() {
        synchronized(this) {
            if (ytdlpState.optString("state") == "updating") return
            ytdlpState = JSONObject().apply {
                put("state", "updating"); put("message", "Updating yt-dlp...")
            }
        }
        thread(isDaemon = true, name = "tg-ytdlp-update") {
            try {
                val before = ytdlpVersion()
                YoutubeDL.getInstance().updateYoutubeDL(app)
                val after = ytdlpVersion()
                ytdlpState = JSONObject().apply {
                    put("state", "done")
                    put("message", "yt-dlp updated $before -> $after. Restart Tuneget+ to use it.")
                    put("from", before); put("to", after)
                }
            } catch (e: Exception) {
                ytdlpState = JSONObject().apply {
                    put("state", "error")
                    put("message", "yt-dlp update failed: " + (e.message ?: e.toString()).take(200))
                }
            }
        }
    }

    // ---------- settings (same keys as desktop SETTINGS) ----------

    private fun prefs() = app.getSharedPreferences("tuneget", 0)
    fun settingsCookiesFile(): String? = prefs().getString("cookies_file", null)?.takeIf { it.isNotEmpty() }
    fun settingsCookiesBrowser(): String? = prefs().getString("cookies_browser", null)?.takeIf { it.isNotEmpty() }
    fun settingsRateLimit(): Int = prefs().getInt("ratelimit", 0)
    fun settingsEmbed(): Boolean = prefs().getBoolean("embed", true)
    fun settingsChapters(): Boolean = prefs().getBoolean("chapters", true)
    fun settingsSkipKnown(): Boolean = prefs().getBoolean("skip_known", true)
    fun settingsSponsorBlock(): String = prefs().getString("sponsorblock", "off") ?: "off"
    fun settingsSbCats(): List<String> {
        val raw = prefs().getString("sb_cats", null) ?: return SB_DEFAULT_CATS
        val list = raw.split(",").map { it.trim() }.filter { it.isNotEmpty() }
        return list.ifEmpty { SB_DEFAULT_CATS }
    }
    fun settingsDownloader(): String = prefs().getString("downloader", "auto") ?: "auto"
    fun settingsConcurrentFragments(): Int = prefs().getInt("concurrent_fragments", 4)
    fun settingsContainer(): String = prefs().getString("container", "mp4") ?: "mp4"
    fun settingsFormatSort(): String = prefs().getString("format_sort", "") ?: ""
    fun settingsSleepInterval(): Int = prefs().getInt("sleep_interval", 1)
    fun settingsNameTemplate(): String = prefs().getString("name_template", "") ?: ""
    fun settingsWriteMeta(): Boolean = prefs().getBoolean("write_meta", false)

    fun settingsJson(): JSONObject = JSONObject().apply {
        put("cookies_file", settingsCookiesFile() ?: "")
        put("cookies_browser", settingsCookiesBrowser() ?: "")
        put("ratelimit", settingsRateLimit())
        put("embed", settingsEmbed())
        put("chapters", settingsChapters())
        put("skip_known", settingsSkipKnown())
        put("sponsorblock", settingsSponsorBlock())
        put("sb_cats", JSONArray(settingsSbCats()))
        put("downloader", settingsDownloader())
        put("concurrent_fragments", settingsConcurrentFragments())
        put("container", settingsContainer())
        put("format_sort", settingsFormatSort())
        put("sleep_interval", settingsSleepInterval())
        put("name_template", settingsNameTemplate())
        put("write_meta", settingsWriteMeta())
    }

    fun applySettings(d: JSONObject): JSONObject {
        val e = prefs().edit()
        if (d.has("cookies_file")) e.putString("cookies_file", d.optString("cookies_file"))
        if (d.has("cookies_browser")) e.putString("cookies_browser", d.optString("cookies_browser"))
        if (d.has("ratelimit")) e.putInt("ratelimit", d.optInt("ratelimit", 0))
        if (d.has("embed")) e.putBoolean("embed", d.optBoolean("embed", true))
        if (d.has("chapters")) e.putBoolean("chapters", d.optBoolean("chapters", true))
        if (d.has("skip_known")) e.putBoolean("skip_known", d.optBoolean("skip_known", true))
        if (d.has("sponsorblock")) e.putString("sponsorblock", d.optString("sponsorblock", "off"))
        if (d.has("sb_cats")) {
            val a = d.optJSONArray("sb_cats")
            if (a != null) {
                e.putString("sb_cats", (0 until a.length()).joinToString(",") { a.getString(it) })
            } else {
                e.putString("sb_cats", d.optString("sb_cats"))
            }
        }
        if (d.has("downloader")) e.putString("downloader", d.optString("downloader", "auto"))
        if (d.has("concurrent_fragments")) e.putInt("concurrent_fragments", d.optInt("concurrent_fragments", 4))
        if (d.has("container")) e.putString("container", d.optString("container", "mp4"))
        if (d.has("format_sort")) e.putString("format_sort", d.optString("format_sort"))
        if (d.has("sleep_interval")) e.putInt("sleep_interval", d.optInt("sleep_interval", 1))
        if (d.has("name_template")) e.putString("name_template", d.optString("name_template"))
        if (d.has("write_meta")) e.putBoolean("write_meta", d.optBoolean("write_meta", false))
        if (d.has("jellyfin_url")) e.putString("jellyfin_url", d.optString("jellyfin_url"))
        if (d.has("jellyfin_token")) e.putString("jellyfin_token", d.optString("jellyfin_token"))
        if (d.has("plex_url")) e.putString("plex_url", d.optString("plex_url"))
        if (d.has("plex_token")) e.putString("plex_token", d.optString("plex_token"))
        e.apply()
        return settingsJson()
    }

    // ---------- helpers ----------

    fun cleanError(e: Exception): String = explainError(e)

}
