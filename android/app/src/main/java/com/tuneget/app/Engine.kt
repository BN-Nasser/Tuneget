package com.tuneget.app

import android.os.Environment
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLException
import com.yausername.youtubedl_android.YoutubeDLRequest
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread

/**
 * Kotlin port of the desktop core.py: same job model, queue, pause/resume/cancel/retry,
 * scheduler, history skipping and option building, driven by yt-dlp on-device.
 */
class Engine(private val app: App, workers: Int = 3) {

    companion object {
        val VIDEO_QUALITIES = listOf("best", "2160", "1440", "1080", "720", "480", "360", "240")
        val AUDIO_FORMATS = listOf("mp3", "m4a", "opus", "best")
        val AUDIO_BITRATES = listOf("320", "256", "192", "128")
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
        val opts: JSONObject = JSONObject()     // format_id, subs[], split_chapters, ratelimit_kbps, run_at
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
        val d = File(app.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "Tuneget")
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
                    put("error", cleanError(e))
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
        val info = dumpJson(url, flat = true)
        val entries = info.optJSONArray("entries")
        if (info.optString("_type") == "playlist" || entries != null) {
            val es = (0 until (entries?.length() ?: 0)).map { entries!!.getJSONObject(it) }
                .filter { it.optString("id").isNotEmpty() || it.optString("url").isNotEmpty() }
            if (es.isEmpty()) throw RuntimeException("Playlist is empty or private")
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

    // ---------- yt-dlp invocation ----------

    private fun baseRequest(url: String): YoutubeDLRequest {
        val r = YoutubeDLRequest(url)
        r.addOption("--no-warnings")
        r.addOption("--retries", "5")
        r.addOption("--fragment-retries", "5")
        r.addOption("--socket-timeout", "20")
        val cookies = settingsCookiesFile()
        if (!cookies.isNullOrEmpty()) r.addOption("--cookies", cookies)
        FFmpegBin.path(app)?.let { r.addOption("--ffmpeg-location", it) }
        return r
    }

    /** -J JSON dump for a link (flat for playlists unless flat=false requested). */
    fun dumpJson(url: String, flat: Boolean): JSONObject {
        val r = baseRequest(url)
        r.addOption("--dump-single-json")
        r.addOption("--skip-download")
        if (flat) r.addOption("--flat-playlist")
        val resp = YoutubeDL.getInstance().execute(r)
        return JSONObject(resp.out)
    }

    private fun buildRequest(j: Job): YoutubeDLRequest {
        val r = baseRequest(j.url)
        File(j.outdir).mkdirs()
        r.addOption("-o", File(j.outdir, "%(title)s.%(ext)s").absolutePath)
        r.addOption("--no-playlist")
        r.addOption("-c")
        r.addOption("--newline")
        r.addOption(
            "--progress-template",
            "download:[tg]|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
        )
        val rl = j.opts.optInt("ratelimit_kbps", 0).takeIf { it > 0 } ?: settingsRateLimit()
        if (rl > 0) r.addOption("--limit-rate", "${rl}K")

        val fid = j.opts.optString("format_id").takeIf { it.isNotEmpty() }
        if (j.mode == "audio") {
            r.addOption("-f", "bestaudio/best")
            r.addOption("-x")
            if (j.afmt != "best") {
                r.addOption("--audio-format", j.afmt)
                if (j.afmt == "mp3") r.addOption("--audio-quality", "${j.bitrate}K")
            }
        } else {
            val h = if (j.quality == "best") "" else "[height<=${j.quality}]"
            val f = if (fid != null) "$fid+ba/$fid/b" else "bv*$h+ba/b$h/b"
            r.addOption("-f", f)
            r.addOption("--merge-output-format", "mp4")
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
            r.addOption(
                "-o",
                "chapter:" + File(j.outdir, "%(title)s - %(section_number)02d %(section_title)s.%(ext)s").absolutePath
            )
        }
        return r
    }

    private fun buildSpotifyRequest(j: Job, ytUrl: String): YoutubeDLRequest {
        val t = j.meta!!
        val r = baseRequest(ytUrl)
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
        val rl = j.opts.optInt("ratelimit_kbps", 0).takeIf { it > 0 } ?: settingsRateLimit()
        if (rl > 0) r.addOption("--limit-rate", "${rl}K")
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
                j.state = State.error
                j.error = cleanError(e)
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
        val pid = "tg${j.id}"
        j.processId = pid
        val req = buildRequest(j)
        try {
            YoutubeDL.getInstance().execute(req, pid) { progress, _, line ->
                handleProgressLine(j, line, progress)
            }
        } catch (e: Exception) {
            checkControl(j)  // honour pause/cancel that destroyed the process
            throw e
        }
        checkControl(j)
        resolveOutFile(j)
        j.state = State.done
        j.pct = 100.0
        j.eta = 0
    }

    private fun runSpotifyJob(j: Job) {
        val t = j.meta!!
        val query = "${t.getString("artist")} - ${t.getString("name")}"
        // find a matching YouTube video (what spotdl does, simplified)
        val search = baseRequest("ytsearch1:$query")
        search.addOption("--dump-single-json")
        search.addOption("--flat-playlist")
        val found = JSONObject(YoutubeDL.getInstance().execute(search).out)
        val entries = found.optJSONArray("entries")
        checkControl(j)
        if (entries == null || entries.length() == 0) throw RuntimeException("No YouTube match for: $query")
        val e0 = entries.getJSONObject(0)
        var ytUrl = e0.optString("url")
        if (!ytUrl.startsWith("http")) ytUrl = "https://www.youtube.com/watch?v=" + e0.getString("id")

        val pid = "tg${j.id}"
        j.processId = pid
        val req = buildSpotifyRequest(j, ytUrl)
        try {
            YoutubeDL.getInstance().execute(req, pid) { progress, _, line ->
                handleProgressLine(j, line, progress)
            }
        } catch (e: Exception) {
            checkControl(j)
            throw e
        }
        checkControl(j)
        resolveOutFile(j)
        j.state = State.processing
        notifyChanged()
        Spotify.tag(app, j)  // proper title/artist/cover tags, best effort
        j.state = State.done
        j.pct = 100.0
        j.eta = 0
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

    /** Export finished file to Downloads/Tuneget and record history. */
    private fun finishJob(j: Job) {
        val histUrl = if (j.url == "spotdl") "spotify:${j.title}" else j.url
        var exported = false
        val f = File(j.file)
        if (f.exists()) {
            val rel = File(j.outdir).name.takeIf { File(j.outdir).name != "Tuneget" }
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

    // ---------- settings (same keys as desktop SETTINGS) ----------

    private fun prefs() = app.getSharedPreferences("tuneget", 0)
    fun settingsCookiesFile(): String? = prefs().getString("cookies_file", null)?.takeIf { it.isNotEmpty() }
    fun settingsRateLimit(): Int = prefs().getInt("ratelimit", 0)
    fun settingsEmbed(): Boolean = prefs().getBoolean("embed", true)
    fun settingsChapters(): Boolean = prefs().getBoolean("chapters", true)
    fun settingsSkipKnown(): Boolean = prefs().getBoolean("skip_known", true)

    fun applySettings(d: JSONObject): JSONObject {
        val e = prefs().edit()
        if (d.has("cookies_file")) e.putString("cookies_file", d.optString("cookies_file"))
        if (d.has("ratelimit")) e.putInt("ratelimit", d.optInt("ratelimit", 0))
        if (d.has("embed")) e.putBoolean("embed", d.optBoolean("embed", true))
        if (d.has("chapters")) e.putBoolean("chapters", d.optBoolean("chapters", true))
        if (d.has("skip_known")) e.putBoolean("skip_known", d.optBoolean("skip_known", true))
        if (d.has("jellyfin_url")) e.putString("jellyfin_url", d.optString("jellyfin_url"))
        if (d.has("jellyfin_token")) e.putString("jellyfin_token", d.optString("jellyfin_token"))
        if (d.has("plex_url")) e.putString("plex_url", d.optString("plex_url"))
        if (d.has("plex_token")) e.putString("plex_token", d.optString("plex_token"))
        e.apply()
        return JSONObject().apply {
            put("cookies_file", prefs().getString("cookies_file", "") ?: "")
            put("ratelimit", prefs().getInt("ratelimit", 0))
            put("embed", settingsEmbed()); put("chapters", settingsChapters()); put("skip_known", settingsSkipKnown())
        }
    }

    // ---------- helpers ----------

    fun cleanError(e: Exception): String {
        val msg = (e as? YoutubeDLException)?.message ?: e.message ?: e.toString()
        return Regex("\u001b\\[[0-9;]*m").replace(msg, "")
            .replace("ERROR: ", "")
            .take(300)
    }

}
