package com.tuneget.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * spotdl replacement for Android. Spotify audio is protected, so (exactly like spotdl)
 * we read the track list from the public Spotify page and find each song on YouTube.
 * Track lists come from the public embed page (no login, public links only).
 */
object Spotify {

    private val RE =
        Regex("open\\.spotify\\.com/(?:intl-[a-z]+/)?(playlist|album|track|artist)/([A-Za-z0-9]+)")

    fun isSpotify(url: String): Boolean = RE.containsMatchIn(url)

    private fun httpGet(url: String, timeoutMs: Int = 15000): String {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = timeoutMs
        c.readTimeout = timeoutMs
        c.setRequestProperty(
            "User-Agent",
            "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
        )
        c.setRequestProperty("Accept-Language", "en-US,en;q=0.9")
        try {
            val code = c.responseCode
            val body = (if (code in 200..299) c.inputStream else c.errorStream)?.bufferedReader()?.readText() ?: ""
            if (code !in 200..299) throw RuntimeException("Spotify page answered HTTP $code")
            return body
        } finally {
            c.disconnect()
        }
    }

    /**
     * -> {"name": ..., "kind": playlist|album|track|artist, "cover": url?, "songs": [{artist,name,duration_ms,uri,cover?}]}
     * Public links only; the public page may list only part of a long playlist (same limit as the desktop app).
     */
    fun read(url: String): JSONObject {
        val m = RE.find(url) ?: throw RuntimeException("Not a Spotify link")
        val kind = m.groupValues[1]
        val id = m.groupValues[2]
        val html = httpGet("https://open.spotify.com/embed/$kind/$id")
        val nd = Regex(
            "<script id=\"__NEXT_DATA__\" type=\"application/json\">(.*?)</script>",
            RegexOption.DOT_MATCHES_ALL
        ).find(html)?.groupValues?.get(1)
            ?: throw RuntimeException("Could not read this Spotify link (private or changed page)")
        val entity = JSONObject(nd)
            .getJSONObject("props").getJSONObject("pageProps")
            .getJSONObject("state").getJSONObject("data").getJSONObject("entity")

        fun coverOf(o: JSONObject): String {
            val ca = o.optJSONObject("coverArt") ?: o.optJSONObject("cover") ?: return ""
            val sources = ca.optJSONArray("sources") ?: return ""
            if (sources.length() == 0) return ""
            var best = sources.getJSONObject(0)
            for (i in 1 until sources.length()) {
                val s = sources.getJSONObject(i)
                if (s.optInt("width", 0) > best.optInt("width", 0)) best = s
            }
            return best.optString("url")
        }

        val songs = JSONArray()
        val trackList = entity.optJSONArray("trackList")
        if (trackList != null && trackList.length() > 0) {
            for (i in 0 until trackList.length()) {
                val t = trackList.getJSONObject(i)
                songs.put(JSONObject().apply {
                    put("name", t.optString("title"))
                    put("artist", t.optString("subtitle"))
                    put("duration_ms", t.optLong("duration"))
                    put("uri", t.optString("uri"))
                })
            }
        } else if (entity.optString("type") == "track") {
            songs.put(JSONObject().apply {
                put("name", entity.optString("title"))
                put("artist", entity.optString("subtitle"))
                put("duration_ms", entity.optLong("duration"))
                put("uri", entity.optString("uri"))
                put("cover", coverOf(entity))
            })
        } else {
            throw RuntimeException("No tracks found (private or unavailable Spotify link)")
        }
        return JSONObject().apply {
            put("name", entity.optString("name").ifEmpty { entity.optString("title").ifEmpty { "Spotify" } })
            put("kind", kind)
            put("cover", coverOf(entity))
            put("songs", songs)
        }
    }

    /** Per-track cover via the public oEmbed endpoint (one extra request, best effort). */
    fun trackCover(uri: String): String {
        return try {
            val id = uri.removePrefix("spotify:track:")
            val body = httpGet(
                "https://open.spotify.com/oembed?url=" +
                        URLEncoder.encode("https://open.spotify.com/track/$id", "UTF-8"), 8000
            )
            JSONObject(body).optString("thumbnail_url")
        } catch (_: Exception) {
            ""
        }
    }

    /**
     * Write proper title/artist/album tags and a cover onto the downloaded audio file
     * (spotdl does this too). Best effort: any failure leaves the file as-is.
     */
    fun tag(app: Context, job: Engine.Job) {
        val t = job.meta ?: return
        val f = File(job.file)
        if (!f.exists()) return
        val ffmpeg = FFmpegBin.path(app) ?: return
        try {
            var coverFile: File? = null
            val coverUrl = t.optString("cover").ifEmpty { trackCover(t.optString("uri")) }
            if (coverUrl.isNotEmpty()) {
                try {
                    val dl = File(app.cacheDir, "cover_${job.id}.jpg")
                    URL(coverUrl).openStream().use { input ->
                        dl.outputStream().use { input.copyTo(it) }
                    }
                    coverFile = dl
                } catch (_: Exception) {
                    coverFile = null
                }
            }
            val tmp = File(f.parentFile, "tag_${f.name}")
            val cf: File? = coverFile
            val cmd = ArrayList<String>().apply {
                add(ffmpeg); add("-y"); add("-i"); add(f.absolutePath)
                cf?.let { add("-i"); add(it.absolutePath) }
                if (cf != null) {
                    add("-map"); add("0:a"); add("-map"); add("1:v")
                    add("-c"); add("copy"); add("-disposition:v:0"); add("attached_pic")
                } else {
                    add("-map"); add("0:a"); add("-c"); add("copy")
                }
                add("-metadata"); add("title=${t.getString("name")}")
                add("-metadata"); add("artist=${t.getString("artist")}")
                job.group?.removePrefix("Spotify: ")?.let { add("-metadata"); add("album=$it") }
                add("-id3v2_version"); add("3")
                add(tmp.absolutePath)
            }
            val pb = ProcessBuilder(cmd).redirectErrorStream(true)
            val p = pb.start()
            p.inputStream.bufferedReader().readText()
            if (p.waitFor() == 0 && tmp.exists() && tmp.length() > 0) {
                tmp.renameTo(f)
                job.size = f.length()
            } else {
                tmp.delete()
            }
            coverFile?.delete()
        } catch (_: Exception) {
        }
    }
}
