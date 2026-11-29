package com.tuneget.app

import android.content.ContentValues
import android.content.Context
import android.os.Build
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import java.io.File

/** Copies a finished download into the public Downloads/Tuneget folder (no storage permission needed). */
object MediaStoreExport {

    /** Returns the public relative path (e.g. "Download/Tuneget/Playlist/x.mp3") on success, else null. */
    fun export(context: Context, file: File, subFolder: String?): String? {
        if (!file.exists()) return null
        return try {
            val ext = file.extension.lowercase()
            val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext)
                ?: if (ext in listOf("mp3", "m4a", "opus")) "audio/*" else "video/*"
            val rel = "Download/Tuneget" + (subFolder?.let { "/$it" } ?: "")
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, file.name)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, rel)
                if (Build.VERSION.SDK_INT >= 29) put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val resolver = context.contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return null
            resolver.openOutputStream(uri)?.use { out ->
                file.inputStream().use { it.copyTo(out) }
            } ?: return null
            if (Build.VERSION.SDK_INT >= 29) {
                values.clear()
                values.put(MediaStore.Downloads.IS_PENDING, 0)
                resolver.update(uri, values, null, null)
            }
            "$rel/${file.name}"
        } catch (_: Exception) {
            null
        }
    }
}
