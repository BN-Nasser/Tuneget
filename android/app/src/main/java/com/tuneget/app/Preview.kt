package com.tuneget.app

import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** /api/preview and /api/analyze: same output shapes as the desktop core.py. */
object Preview {

    fun run(engine: Engine, urls: List<String>): List<JSONObject> {
        if (urls.isEmpty()) return emptyList()
        val pool = Executors.newFixedThreadPool(minOf(4, urls.size))
        val futures = urls.map { u ->
            pool.submit<JSONObject> {
                try {
                    one(engine, u)
                } catch (e: Exception) {
                    JSONObject().apply {
                        put("url", u)
                        put("error", engine.cleanError(e))
                    }
                }
            }
        }
        pool.shutdown()
        pool.awaitTermination(120, TimeUnit.SECONDS)
        return futures.map { it.get() }
    }

    private fun thumb(id: String): String =
        if (id.isNotEmpty()) "https://i.ytimg.com/vi/$id/hqdefault.jpg" else ""

    private fun one(engine: Engine, url: String): JSONObject {
        if (Spotify.isSpotify(url)) {
            val info = Spotify.read(url)
            val songs = info.getJSONArray("songs")
            val items = JSONArray()
            val n = minOf(200, songs.length())
            for (i in 0 until n) {
                val t = songs.getJSONObject(i)
                items.put(JSONObject().apply {
                    put("title", "${t.getString("artist")} - ${t.getString("name")}")
                    put("duration", t.optLong("duration") / 1000.0)
                })
            }
            return JSONObject().apply {
                put("url", url); put("kind", "spotify")
                put("title", info.getString("name"))
                put("count", songs.length())
                put("thumbnail", info.optString("cover"))
                put("items", items)
                put("chapters", JSONArray())
            }
        }
        val (info, client) = engine.dumpJsonWithClient(url, flat = true)
        val entries = info.optJSONArray("entries")
        if (info.optString("_type") == "playlist" || entries != null) {
            val es = entries ?: JSONArray()
            val items = JSONArray()
            val n = minOf(200, es.length())
            var firstThumb = ""
            for (i in 0 until n) {
                val e = es.getJSONObject(i)
                val id = e.optString("id")
                val th = thumb(id)
                if (firstThumb.isEmpty()) firstThumb = th
                items.put(JSONObject().apply {
                    put("title", e.optString("title").ifEmpty { id })
                    put("duration", if (e.has("duration") && !e.isNull("duration")) e.getDouble("duration") else JSONObject.NULL)
                    put("thumb", th)
                })
            }
            return JSONObject().apply {
                put("url", url); put("kind", "playlist")
                put("title", info.optString("title").ifEmpty { "Playlist" })
                put("count", es.length())
                put("thumbnail", firstThumb)
                put("items", items)
                put("chapters", JSONArray())
                put("client", client)
            }
        }
        // single video: full analyze for chapters
        val a = Analyze.run(engine, url)
        return JSONObject().apply {
            put("url", url); put("kind", "video")
            put("title", a.optString("title"))
            put("count", 1)
            put("duration", a.opt("duration") ?: JSONObject.NULL)
            put("uploader", a.optString("uploader"))
            put("thumbnail", a.optString("thumbnail"))
            put("chapters", a.optJSONArray("chapters") ?: JSONArray())
            put("items", JSONArray())
            put("client", a.optString("client"))
        }
    }
}

object Analyze {

    fun run(engine: Engine, url: String): JSONObject {
        if (Spotify.isSpotify(url)) {
            val info = Spotify.read(url)
            val songs = info.getJSONArray("songs")
            val items = JSONArray()
            val n = minOf(200, songs.length())
            for (i in 0 until n) {
                val t = songs.getJSONObject(i)
                items.put(JSONObject().apply {
                    put("title", "${t.getString("artist")} - ${t.getString("name")}")
                })
            }
            return JSONObject().apply {
                put("kind", "spotify"); put("title", info.getString("name"))
                put("count", songs.length()); put("formats", JSONArray())
                put("entries", items); put("chapters", JSONArray()); put("subtitles", JSONArray())
            }
        }
        val (flat, flatClient) = engine.dumpJsonWithClient(url, flat = true)
        val entries = flat.optJSONArray("entries")
        if (flat.optString("_type") == "playlist" || entries != null) {
            val es = entries ?: JSONArray()
            val items = JSONArray()
            val n = minOf(300, es.length())
            for (i in 0 until n) {
                val e = es.getJSONObject(i)
                items.put(JSONObject().apply {
                    put("title", e.optString("title").ifEmpty { e.optString("id") })
                    put("duration", if (e.has("duration") && !e.isNull("duration")) e.getDouble("duration") else JSONObject.NULL)
                })
            }
            return JSONObject().apply {
                put("kind", "playlist")
                put("title", flat.optString("title").ifEmpty { "Playlist" })
                put("count", es.length()); put("formats", JSONArray())
                put("entries", items); put("chapters", JSONArray()); put("subtitles", JSONArray())
                put("client", flatClient)
            }
        }
        val (info, infoClient) = engine.dumpJsonWithClient(url, flat = false)
        val fmts = JSONArray()
        val fs = info.optJSONArray("formats") ?: JSONArray()
        val list = ArrayList<JSONObject>()
        for (i in 0 until fs.length()) {
            val f = fs.getJSONObject(i)
            val fid = f.optString("format_id")
            val vcodec = f.optString("vcodec")
            if (fid.isEmpty() || vcodec.isEmpty() || vcodec == "none") continue
            val size = if (f.has("filesize") && !f.isNull("filesize")) f.getLong("filesize")
            else if (f.has("filesize_approx") && !f.isNull("filesize_approx")) f.getLong("filesize_approx") else 0L
            val height = f.optInt("height", 0)
            val fps = f.optDouble("fps", 0.0)
            val label = buildString {
                append("${height}p")
                if (fps > 0) append(" ${fps.toInt()}fps")
                append(" · ${vcodec.split(".")[0]}")
                append(" · ${Engine.sizeLabel(size)}")
            }
            list.add(JSONObject().apply {
                put("id", fid)
                put("height", height)
                put("fps", if (fps > 0) fps else JSONObject.NULL)
                put("vcodec", vcodec.split(".")[0])
                put("acodec", f.optString("acodec", "none").split(".")[0])
                put("size", if (size > 0) size else JSONObject.NULL)
                put("label", label)
            })
        }
        list.sortWith(compareBy({ it.optInt("height", 0) }, { it.optDouble("fps", 0.0) }))
        list.forEach { fmts.put(it) }

        val subsKeys = sortedSetOf<String>()
        info.optJSONObject("subtitles")?.keys()?.forEach { subsKeys.add(it) }
        info.optJSONObject("automatic_captions")?.keys()?.forEach { subsKeys.add(it) }

        val chapters = JSONArray()
        info.optJSONArray("chapters")?.let { ch ->
            for (i in 0 until ch.length()) {
                val c = ch.getJSONObject(i)
                chapters.put(JSONObject().apply {
                    put("title", c.optString("title"))
                    put("start", c.optDouble("start_time"))
                    put("end", c.optDouble("end_time"))
                })
            }
        }
        return JSONObject().apply {
            put("kind", "video")
            put("title", info.optString("title"))
            put("duration", if (info.has("duration") && !info.isNull("duration")) info.getDouble("duration") else JSONObject.NULL)
            put("count", 1)
            put("uploader", info.optString("uploader"))
            put("thumbnail", info.optString("thumbnail"))
            put("formats", fmts)
            put("entries", JSONArray())
            put("chapters", chapters)
            put("subtitles", JSONArray(subsKeys.take(60)))
            put("client", infoClient)
        }
    }
}
