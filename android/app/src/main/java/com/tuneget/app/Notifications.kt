package com.tuneget.app

import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat

object Notifications {

    fun done(app: Context, job: Engine.Job) {
        try {
            val tap = PendingIntent.getActivity(
                app, 0, Intent(app, MainActivity::class.java),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
            )
            val n = NotificationCompat.Builder(app, "finished")
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Downloaded")
                .setContentText(job.title)
                .setContentIntent(tap)
                .setAutoCancel(true)
                .build()
            app.getSystemService(NotificationManager::class.java)
                .notify((job.id % 100000).toInt(), n)
        } catch (_: Exception) {
        }
    }
}
