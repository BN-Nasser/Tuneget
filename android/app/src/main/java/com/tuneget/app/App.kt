package com.tuneget.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.UUID

class App : Application() {

    companion object {
        const val APP_NAME = "Tuneget+"
        const val VERSION = "1.1.0"
        const val UPDATE_URL =
            "https://raw.githubusercontent.com/BN-Nasser/TunegetPlus/main/latest.json"
        lateinit var instance: App
            private set
    }

    lateinit var store: Store
        private set
    lateinit var engine: Engine
        private set
    lateinit var updater: Updater
        private set

    var server: LocalServer? = null
        private set
    var serverPort: Int = 0
        private set
    val sessionToken: String = UUID.randomUUID().toString().replace("-", "")

    /** Set by MainActivity while engine/YoutubeDL are being prepared. */
    @Volatile var initStatus: String = "Starting…"
    @Volatile var initError: String? = null
    val ready = CompletableDeferred<Boolean>()

    /** Text shared into the app (ACTION_SEND), consumed by the Link tab. */
    @Volatile var pendingShare: String? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        store = Store(this)
        updater = Updater(this)
        createChannels()
    }

    /** One-time heavy init: yt-dlp + ffmpeg extraction, engine, local server. */
    suspend fun initBackend(onStatus: (String) -> Unit) {
        withContext(Dispatchers.IO) {
            try {
                onStatus("Preparing the download engine (first run takes a moment)…")
                try {
                    YoutubeDL.getInstance().init(this@App)
                } catch (e: YoutubeDLException) {
                    // Binaries may already be extracted from a previous run; try updating instead.
                    try {
                        YoutubeDL.getInstance().updateYoutubeDL(this@App)
                    } catch (e2: Exception) {
                        throw e
                    }
                }
                onStatus("Preparing ffmpeg…")
                try {
                    FFmpeg.getInstance().init(this@App)
                } catch (_: Exception) {
                    // ffmpeg optional at init; Health tab reports it.
                }
                onStatus("Restoring your queue…")
                engine = Engine(this@App)
                engine.startYtdlpAutoUpdate()
                onStatus("Starting the interface…")
                val srv = LocalServer(this@App, 0)
                srv.start()
                server = srv
                serverPort = srv.listeningPort
                ready.complete(true)
            } catch (e: Exception) {
                initError = e.message ?: e.toString()
                ready.complete(false)
            }
        }
    }

    private fun createChannels() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(
                "downloads",
                getString(R.string.channel_downloads),
                NotificationManager.IMPORTANCE_LOW
            )
        )
        nm.createNotificationChannel(
            NotificationChannel(
                "finished",
                getString(R.string.channel_done),
                NotificationManager.IMPORTANCE_DEFAULT
            )
        )
        nm.createNotificationChannel(
            NotificationChannel(
                "updates",
                "Updates",
                NotificationManager.IMPORTANCE_DEFAULT
            )
        )
    }

    fun baseUrl(): String = "http://127.0.0.1:$serverPort"
}
