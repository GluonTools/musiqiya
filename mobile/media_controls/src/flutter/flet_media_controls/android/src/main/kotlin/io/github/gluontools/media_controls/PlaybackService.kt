package io.github.gluontools.media_controls

import android.app.Notification
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log

private const val NOTIFICATION_ID = 7301

/** Holds the notification, so that Android lets the app play with the screen off. All on the main thread. */
class PlaybackService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val shown = latest
        if (shown != null) {
            // Android closes an app that starts such a service and does not do this at once
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, shown, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
            } else {
                startForeground(NOTIFICATION_ID, shown)
            }
        }
        started = true
        if (hidden || shown == null) finish()
        return START_NOT_STICKY
    }

    /** The app was swiped away: the music stops with it. */
    override fun onTaskRemoved(rootIntent: Intent?) = finish()

    override fun onDestroy() {
        started = false
        starting = false
        super.onDestroy()
    }

    private fun finish() {
        @Suppress("DEPRECATION")
        stopForeground(true)
        stopSelf()
    }

    companion object {
        private var latest: Notification? = null
        private var starting = false
        private var started = false
        private var hidden = true

        private fun manager(context: Context) =
            context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

        fun show(context: Context, notification: Notification) {
            latest = notification
            hidden = false
            if (started) {
                manager(context).notify(NOTIFICATION_ID, notification)
                return
            }
            if (starting) return        // onStartCommand shows the latest
            try {
                val intent = Intent(context, PlaybackService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
                starting = true
            } catch (e: IllegalStateException) {    // not allowed right now, from the background
                Log.w("MediaControls", "no foreground service", e)
                manager(context).notify(NOTIFICATION_ID, notification)
            }
        }

        fun hide(context: Context) {
            hidden = true
            if (started) {
                context.stopService(Intent(context, PlaybackService::class.java))
                started = false
                starting = false
            }                           // still starting: onStartCommand ends it
            manager(context).cancel(NOTIFICATION_ID)
        }
    }
}
