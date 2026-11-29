package com.tuneget.app

import android.content.Context
import java.io.File

/** Locates the ffmpeg binary bundled by the youtubedl-android ffmpeg package. */
object FFmpegBin {

    @Volatile private var cached: String? = null

    fun path(context: Context): String? {
        cached?.let { return it }
        val root = context.noBackupFilesDir
        val candidates = listOf(
            File(root, "youtubedl-android/ffmpeg/usr/bin/ffmpeg"),
            File(root, "ffmpeg/usr/bin/ffmpeg"),
            File(root, "youtubedl-android/usr/bin/ffmpeg")
        )
        candidates.firstOrNull { it.exists() && it.canExecute() }?.let {
            cached = it.absolutePath
            return cached
        }
        // last resort: search the directory tree
        findExec(root, "ffmpeg", 4)?.let {
            cached = it
            return cached
        }
        return null
    }

    private fun findExec(dir: File, name: String, depth: Int): String? {
        if (depth < 0) return null
        dir.listFiles()?.forEach { f ->
            if (f.isFile && f.name == name && f.canExecute()) return f.absolutePath
            if (f.isDirectory) {
                findExec(f, name, depth - 1)?.let { return it }
            }
        }
        return null
    }
}
