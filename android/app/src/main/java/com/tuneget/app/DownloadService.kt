package com.tuneget.app

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat

/** Keeps downloads alive with the screen off and shows overall progress. */
class DownloadService : Service() {

    companion object {
        private const val ID = 42
        private var wakeLock: PowerManager.WakeLock? = null

        fun sync(context: Context) {
            val engine = try { App.instance.engineOrNull() } catch (_: Exception) { null }
            val active = engine?.hasActive() == true
            val i = Intent(context, DownloadService::class.java)
            if (active) {
                context.startForegroundService(i)
            } else {
                context.stopService(i)
            }
        }

        fun pushProgress(context: Context) {
            if (instance != null) instance?.updateNotification()
        }

        @Volatile private var instance: DownloadService? = null
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "tuneget:downloads").apply {
            setReferenceCounted(false)
            acquire(4 * 60 * 60 * 1000L)  // 4h cap, released on stop
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(ID, buildNotification())
        return START_STICKY
    }

    override fun onDestroy() {
        instance = null
        try { wakeLock?.let { if (it.isHeld) it.release() } } catch (_: Exception) {}
        super.onDestroy()
    }

    fun updateNotification() {
        try {
            val nm = getSystemService(android.app.NotificationManager::class.java)
            nm.notify(ID, buildNotification())
        } catch (_: Exception) {
        }
    }

    private fun buildNotification(): Notification {
        val engine = App.instance.engineOrNull()
        val (active, pct) = engine?.overallProgress() ?: (0 to 0)
        val tap = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, "downloads")
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle("Tuneget+")
            .setContentText(if (active > 0) "$active download(s) running · $pct%" else "Working…")
            .setProgress(100, pct, active == 0)
            .setOngoing(true)
            .setContentIntent(tap)
            .build()
    }
}

private fun App.engineOrNull(): Engine? = try { engine } catch (_: Exception) { null }
