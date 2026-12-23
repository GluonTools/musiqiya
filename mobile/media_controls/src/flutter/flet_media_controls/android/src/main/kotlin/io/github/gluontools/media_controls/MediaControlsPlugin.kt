package io.github.gluontools.media_controls

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioManager
import android.media.MediaMetadata
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Build
import android.util.Log
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

private const val TAG = "MediaControls"
private const val CHANNEL_ID = "playback"
private const val ACTION = "io.github.gluontools.media_controls.ACTION"
private const val EXTRA = "name"

/** Shows what the app plays in a media session: the lock screen, the notification and headphones use it. */
class MediaControlsPlugin : FlutterPlugin, MethodChannel.MethodCallHandler {
    private lateinit var context: Context
    private lateinit var channel: MethodChannel
    private var session: MediaSession? = null

    /** Buttons of the notification, and headphones being unplugged. */
    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(c: Context, intent: Intent) {
            when (intent.action) {
                AudioManager.ACTION_AUDIO_BECOMING_NOISY -> send("pause")
                ACTION -> intent.getStringExtra(EXTRA)?.let { send(it) }
            }
        }
    }

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        context = binding.applicationContext
        channel = MethodChannel(binding.binaryMessenger, "gluontools/media_controls")
        channel.setMethodCallHandler(this)
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        channel.setMethodCallHandler(null)
        hide()
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        try {
            when (call.method) {
                "show" -> {
                    show(
                        call.argument<String>("title") ?: "",
                        call.argument<String>("artist") ?: "",
                        call.argument<Number>("duration")?.toLong() ?: 0L,
                        call.argument<Number>("position")?.toLong() ?: 0L,
                        call.argument<Boolean>("playing") ?: false,
                    )
                    result.success(null)
                }
                "hide" -> {
                    hide()
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        } catch (e: Exception) {
            Log.w(TAG, "${call.method} failed", e)
            result.error("media_controls", e.toString(), null)
        }
    }

    private fun send(action: String, position: Long = 0L) {
        channel.invokeMethod("action", mapOf("action" to action, "position" to position))
    }

    private fun open(): MediaSession {
        session?.let { return it }
        val opened = MediaSession(context, "Musiqiya")
        opened.setCallback(object : MediaSession.Callback() {
            override fun onPlay() = send("play")
            override fun onPause() = send("pause")
            override fun onSkipToNext() = send("next")
            override fun onSkipToPrevious() = send("previous")
            override fun onStop() = send("stop")
            override fun onSeekTo(pos: Long) = send("seek", pos)
        })
        val filter = IntentFilter(ACTION)
        filter.addAction(AudioManager.ACTION_AUDIO_BECOMING_NOISY)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            // only the system can send "becoming noisy"; ours names this app's package
            context.registerReceiver(receiver, filter)
        }
        session = opened
        return opened
    }

    private fun show(title: String, artist: String, duration: Long, position: Long, playing: Boolean) {
        val current = open()
        current.setMetadata(
            MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, artist)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, duration)
                .build()
        )
        current.setPlaybackState(
            PlaybackState.Builder()
                .setActions(
                    PlaybackState.ACTION_PLAY or PlaybackState.ACTION_PAUSE or PlaybackState.ACTION_PLAY_PAUSE or
                        PlaybackState.ACTION_SKIP_TO_NEXT or PlaybackState.ACTION_SKIP_TO_PREVIOUS or
                        PlaybackState.ACTION_SEEK_TO or PlaybackState.ACTION_STOP
                )
                .setState(
                    if (playing) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED,
                    position, if (playing) 1f else 0f
                )
                .build()
        )
        current.isActive = true
        PlaybackService.show(context, notification(current, title, artist, playing))
    }

    private fun hide() {
        val current = session ?: return
        session = null
        try {
            context.unregisterReceiver(receiver)
        } catch (e: IllegalArgumentException) {
            Log.w(TAG, "not registered", e)
        }
        current.isActive = false
        current.release()
        PlaybackService.hide(context)
    }

    private fun button(icon: Int, label: String, action: String, request: Int): Notification.Action {
        val intent = Intent(ACTION).setPackage(context.packageName).putExtra(EXTRA, action)
        val pending = PendingIntent.getBroadcast(
            context, request, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        @Suppress("DEPRECATION")
        return Notification.Action.Builder(icon, label, pending).build()
    }

    private fun notification(session: MediaSession, title: String, artist: String, playing: Boolean): Notification {
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "Playing", NotificationManager.IMPORTANCE_LOW)
            )
            Notification.Builder(context, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context)
        }
        context.packageManager.getLaunchIntentForPackage(context.packageName)?.let {
            builder.setContentIntent(PendingIntent.getActivity(context, 0, it, PendingIntent.FLAG_IMMUTABLE))
        }
        return builder
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(title)
            .setContentText(artist)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setOngoing(playing)
            .setShowWhen(false)
            .addAction(button(android.R.drawable.ic_media_previous, "Previous", "previous", 1))
            .addAction(
                if (playing) button(android.R.drawable.ic_media_pause, "Pause", "pause", 2)
                else button(android.R.drawable.ic_media_play, "Play", "play", 3)
            )
            .addAction(button(android.R.drawable.ic_media_next, "Next", "next", 4))
            .setStyle(
                Notification.MediaStyle().setMediaSession(session.sessionToken).setShowActionsInCompactView(0, 1, 2)
            )
            .build()
    }
}
