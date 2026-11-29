package com.tuneget.app

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** Ask Jellyfin/Plex to rescan (same behaviour as the desktop media-refresh command). */
object MediaRefresh {

    fun refresh(kind: String, baseUrl: String, token: String): JSONObject {
        val base = baseUrl.trimEnd('/')
        if (base.isEmpty() || token.isEmpty()) {
            throw RuntimeException("Set ${kind.uppercase()}_URL and ${kind.uppercase()}_TOKEN first (Health tab)")
        }
        val c: HttpURLConnection = when (kind.lowercase()) {
            "jellyfin" -> (URL("$base/Library/Refresh").openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                setRequestProperty("X-Emby-Token", token)
            }
            "plex" -> (URL("$base/library/sections/all/refresh?X-Plex-Token=$token").openConnection() as HttpURLConnection)
            else -> throw RuntimeException("Unsupported media server")
        }
        c.connectTimeout = 15000
        c.readTimeout = 15000
        try {
            val code = c.responseCode
            if (code !in 200..299) throw RuntimeException("${kind} answered HTTP $code")
        } finally {
            c.disconnect()
        }
        return JSONObject().apply {
            put("status", "refresh requested")
            put("server", kind)
        }
    }
}
