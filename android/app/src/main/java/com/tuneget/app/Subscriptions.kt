package com.tuneget.app

import org.json.JSONArray
import org.json.JSONObject
import kotlin.concurrent.thread

/** Follow a channel/playlist: check periodically, queue only videos newer than the last seen one. */
class Subscriptions(private val engine: Engine) {

    private val store = engine.store

    init {
        thread(isDaemon = true, name = "tg-subs") { loop() }
    }

    fun add(url: String, interval: Long, mode: String, quality: String, afmt: String): JSONObject {
        val info = engine.dumpJson(url, flat = true)
        val entries = info.optJSONArray("entries")
        var last: String? = null
        if (entries != null && entries.length() > 0) {
            val e0 = entries.getJSONObject(0)
            last = e0.optString("id").ifEmpty { null }  // existing videos count as already seen
        }
        val spec = JSONObject().apply {
            put("mode", mode); put("quality", quality); put("afmt", afmt)
        }
        store.subAdd(url, info.optString("title").ifEmpty { url }, interval, last, spec.toString())
        return JSONObject().apply {
            put("title", info.optString("title"))
            put("last_id", last ?: JSONObject.NULL)
        }
    }

    fun list(): List<JSONObject> = store.subList()

    fun remove(id: Long) = store.subRemove(id)

    /** Queue videos newer than the row's last_id. Returns the new video ids. */
    fun check(row: JSONObject): JSONArray {
        val newIds = JSONArray()
        try {
            val req = engine.dumpJson(row.getString("url"), flat = true)
            val entries = req.optJSONArray("entries") ?: JSONArray()
            val ids = (0 until entries.length())
                .map { entries.getJSONObject(it).optString("id") }
                .filter { it.isNotEmpty() }
            val lastId = row.optString("last_id")
            val fresh = if (lastId.isNotEmpty() && ids.contains(lastId)) {
                ids.subList(0, ids.indexOf(lastId))
            } else if (lastId.isEmpty()) {
                ids
            } else {
                emptyList()
            }
            if (fresh.isNotEmpty()) {
                val spec = JSONObject(row.optString("spec").ifEmpty { "{}" })
                val urls = fresh.reversed().map { "https://www.youtube.com/watch?v=$it" }
                engine.add(
                    urls, spec.optString("mode", "video"), spec.optString("quality", "best"),
                    spec.optString("afmt", "mp3"), "192", null, JSONObject()
                )
                store.subSetLastId(row.getLong("id"), fresh[0])
                fresh.forEach { newIds.put(it) }
            }
        } catch (_: Exception) {
        }
        store.subTouch(row.getLong("id"))
        return newIds
    }

    private fun loop() {
        while (true) {
            Thread.sleep(30_000)
            store.subList(onlyActive = true).forEach { row ->
                try {
                    if (System.currentTimeMillis() / 1000.0 - row.optDouble("last_check", 0.0) >= row.getLong("interval")) {
                        check(row)
                    }
                } catch (_: Exception) {
                    store.subTouch(row.getLong("id"))
                }
            }
        }
    }
}
