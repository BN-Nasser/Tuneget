package com.tuneget.app

import android.content.ContentValues
import android.content.Context
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import androidx.annotation.RequiresApi
import java.io.File

/** Copies a finished download into the public Downloads/Tuneget+ folder (no storage permission needed on API 29+). */
object MediaStoreExport {

    /** Returns the public relative path (e.g. "Download/Tuneget+/Playlist/x.mp3") on success, else null. */
    fun export(context: Context, file: File, subFolder: String?): String? {
        if (!file.exists()) return null
        return try {
            if (Build.VERSION.SDK_INT >= 29) exportScoped(context, file, subFolder)
            else exportLegacy(file, subFolder)
        } catch (_: Exception) {
            null
        }
    }

    /** API 29+: scoped-storage insert into Downloads/Tuneget+. */
    @RequiresApi(29)
    private fun exportScoped(context: Context, file: File, subFolder: String?): String? {
        val ext = file.extension.lowercase()
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext)
            ?: if (ext in listOf("mp3", "m4a", "opus")) "audio/*" else "video/*"
        val rel = "Download/Tuneget+" + (subFolder?.let { "/$it" } ?: "")
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, file.name)
            put(MediaStore.Downloads.MIME_TYPE, mime)
            put(MediaStore.Downloads.RELATIVE_PATH, rel)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val resolver = context.contentResolver
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return null
        resolver.openOutputStream(uri)?.use { out ->
            file.inputStream().use { it.copyTo(out) }
        } ?: return null
        values.clear()
        values.put(MediaStore.Downloads.IS_PENDING, 0)
        resolver.update(uri, values, null, null)
        return "$rel/${file.name}"
    }

    /** API 26-28: plain file copy into the public Downloads/Tuneget+ folder.
     *  Needs WRITE_EXTERNAL_STORAGE on those versions; on failure (no permission)
     *  returns null and the caller keeps the file in the app's own folder. */
    @Suppress("DEPRECATION")
    private fun exportLegacy(file: File, subFolder: String?): String? {
        val base = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
        val dir = File(base, "Tuneget+" + (subFolder?.let { "/$it" } ?: ""))
        if (!dir.exists() && !dir.mkdirs()) return null
        val dest = File(dir, file.name)
        file.inputStream().use { input -> dest.outputStream().use { input.copyTo(it) } }
        return "Download/Tuneget+" + (subFolder?.let { "/$it" } ?: "") + "/${file.name}"
    }
}
