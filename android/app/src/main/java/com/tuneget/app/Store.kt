package com.tuneget.app

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONObject
import java.io.File

/**
 * Same schema and semantics as the desktop store.py:
 * history(url PK, title, file, mode, size, done_at) + exported flag for MediaStore copies,
 * queue(id, spec JSON), subs(id, url UNIQUE, title, interval, last_id, last_check, spec JSON, paused).
 */
class Store(context: Context) : SQLiteOpenHelper(context, "tuneget.db", null, 1) {

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE IF NOT EXISTS history(url TEXT PRIMARY KEY, title TEXT, file TEXT, mode TEXT, size INTEGER, done_at REAL, exported INTEGER DEFAULT 0)")
        db.execSQL("CREATE TABLE IF NOT EXISTS queue(id INTEGER PRIMARY KEY, spec TEXT)")
        db.execSQL("CREATE TABLE IF NOT EXISTS subs(id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT UNIQUE, title TEXT, interval INTEGER, last_id TEXT, last_check REAL, spec TEXT, paused INTEGER DEFAULT 0)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {}

    @Synchronized
    fun addHistory(url: String, title: String, file: String, mode: String, size: Long, exported: Boolean) {
        writableDatabase.execSQL(
            "INSERT OR REPLACE INTO history VALUES(?,?,?,?,?,?,?)",
            arrayOf(url, title, file, mode, size, System.currentTimeMillis() / 1000.0, if (exported) 1 else 0)
        )
    }

    @Synchronized
    fun history(limit: Int = 200): List<JSONObject> {
        val out = ArrayList<JSONObject>()
        readableDatabase.rawQuery(
            "SELECT * FROM history ORDER BY done_at DESC LIMIT ?",
            arrayOf(limit.toString())
        ).use { c ->
            while (c.moveToNext()) {
                out.add(JSONObject().apply {
                    put("url", c.getString(0))
                    put("title", c.getString(1))
                    put("file", c.getString(2))
                    put("mode", c.getString(3))
                    put("size", c.getLong(4))
                    put("done_at", c.getDouble(5))
                    put("exported", c.getInt(6))
                })
            }
        }
        return out
    }

    /** True when the URL was downloaded before and the file is still around (or was exported). */
    @Synchronized
    fun inHistory(url: String): Boolean {
        readableDatabase.rawQuery("SELECT file, exported FROM history WHERE url=?", arrayOf(url)).use { c ->
            if (!c.moveToFirst()) return false
            val file = c.getString(0) ?: ""
            val exported = c.getInt(1) == 1
            if (file.isEmpty()) return false
            return exported || File(file).exists()
        }
    }

    @Synchronized
    fun clearHistory() = writableDatabase.execSQL("DELETE FROM history")

    @Synchronized
    fun saveQueue(specs: List<Pair<Long, String>>) {
        writableDatabase.apply {
            beginTransaction()
            try {
                execSQL("DELETE FROM queue")
                specs.forEach { (id, spec) ->
                    execSQL("INSERT INTO queue(id,spec) VALUES(?,?)", arrayOf(id, spec))
                }
                setTransactionSuccessful()
            } finally {
                endTransaction()
            }
        }
    }

    @Synchronized
    fun loadQueue(): List<JSONObject> {
        val out = ArrayList<JSONObject>()
        readableDatabase.rawQuery("SELECT spec FROM queue ORDER BY id", null).use { c ->
            while (c.moveToNext()) {
                try {
                    out.add(JSONObject(c.getString(0)))
                } catch (_: Exception) {
                }
            }
        }
        return out
    }

    @Synchronized
    fun subAdd(url: String, title: String, interval: Long, lastId: String?, spec: String) {
        writableDatabase.execSQL(
            "INSERT OR REPLACE INTO subs(url,title,interval,last_id,last_check,spec) VALUES(?,?,?,?,?,?)",
            arrayOf(url, title, maxOf(60, interval), lastId, System.currentTimeMillis() / 1000.0, spec)
        )
    }

    @Synchronized
    fun subList(onlyActive: Boolean = false): List<JSONObject> {
        val out = ArrayList<JSONObject>()
        val sql = if (onlyActive) "SELECT * FROM subs WHERE paused=0" else "SELECT * FROM subs"
        readableDatabase.rawQuery(sql, null).use { c ->
            while (c.moveToNext()) {
                out.add(JSONObject().apply {
                    put("id", c.getLong(0))
                    put("url", c.getString(1))
                    put("title", c.getString(2))
                    put("interval", c.getLong(3))
                    put("last_id", c.getString(4) ?: JSONObject.NULL)
                    put("last_check", c.getDouble(5))
                    put("spec", c.getString(6) ?: "{}")
                    put("paused", c.getInt(7))
                })
            }
        }
        return out
    }

    @Synchronized
    fun subGet(id: Long): JSONObject? = subList().firstOrNull { it.getLong("id") == id }

    @Synchronized
    fun subRemove(id: Long) = writableDatabase.execSQL("DELETE FROM subs WHERE id=?", arrayOf(id))

    @Synchronized
    fun subSetLastId(id: Long, lastId: String) =
        writableDatabase.execSQL("UPDATE subs SET last_id=? WHERE id=?", arrayOf(lastId, id))

    @Synchronized
    fun subTouch(id: Long) = writableDatabase.execSQL(
        "UPDATE subs SET last_check=? WHERE id=?",
        arrayOf(System.currentTimeMillis() / 1000.0, id)
    )
}
