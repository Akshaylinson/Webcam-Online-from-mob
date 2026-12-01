package com.droidcast.receiver

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.media.MediaCodec
import android.media.MediaFormat
import android.os.Binder
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import android.view.Surface
import java.io.DataInputStream
import java.io.EOFException
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Executors
import kotlin.concurrent.thread

class StreamService : Service() {
    enum class State { CONNECTING, CONNECTED, DISCONNECTED, ERROR }
    inner class LocalBinder : Binder() {
        val service get() = this@StreamService
    }

    var statusCallback: ((State, String) -> Unit)? = null
    private val main = Handler(Looper.getMainLooper())
    private var current: Session? = null

    // Each worker owns its sockets and decoder. Late callbacks from a previous
    // surface or connection must never change the state of the current one.
    private class Session {
        val video = Socket()
        val input = Socket()
        val writer = Executors.newSingleThreadExecutor()
        fun close() {
            video.close()
            input.close()
            writer.shutdownNow()
        }
    }

    override fun onBind(intent: Intent): IBinder = LocalBinder()

    fun connect(surface: Surface, port: Int, inputPort: Int, width: Int, height: Int) {
        if (current != null) return
        val session = Session()
        current = session
        val notifications = getSystemService(NotificationManager::class.java)
        val channel = "droidcast_stream"
        notifications.createNotificationChannel(NotificationChannel(channel, "Droidcast Stream",
            NotificationManager.IMPORTANCE_LOW))
        startForeground(1, Notification.Builder(this, channel)
            .setContentTitle("Droidcast Second Screen")
            .setSmallIcon(android.R.drawable.ic_menu_view).build())
        statusCallback?.invoke(State.CONNECTING, "Waiting for desktop video…")
        thread(name = "droidcast-stream") {
            var codec: MediaCodec? = null
            try {
                session.video.connect(InetSocketAddress("127.0.0.1", port), 3000)
                try {
                    session.input.connect(InetSocketAddress("127.0.0.1", inputPort), 1500)
                    session.input.tcpNoDelay = true
                } catch (e: Exception) {
                    Log.w("Droidcast", "Touch connection unavailable", e)
                }
                val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height)
                format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, MAX_FRAME)
                val decoder = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
                codec = decoder
                decoder.configure(format, surface, null, 0)
                var presented = false
                decoder.setOnFrameRenderedListener({ _, _, _ ->
                    if (!presented && current === session) {
                        presented = true
                        Log.i("Droidcast", "First desktop frame rendered (${width}x${height})")
                        statusCallback?.invoke(State.CONNECTED, "Connected")
                    }
                }, main)
                decoder.start()
                decode(session, decoder)
            } catch (e: Exception) {
                main.post {
                    if (current === session) {
                        val ended = e is EOFException
                        finishSession(session)
                        val msg = if (ended) "Desktop stream ended" else "Stream failed: ${e.message}"
                        Log.i("Droidcast", msg)
                        statusCallback?.invoke(if (ended) State.DISCONNECTED else State.ERROR, msg)
                    }
                }
            } finally {
                codec?.release()
            }
        }
    }

    private fun decode(session: Session, codec: MediaCodec) {
        val input = DataInputStream(session.video.getInputStream().buffered())
        val info = MediaCodec.BufferInfo()
        fun renderAvailable() {
            while (true) {
                val index = codec.dequeueOutputBuffer(info, 0)
                if (index == MediaCodec.INFO_TRY_AGAIN_LATER) return
                if (index >= 0) codec.releaseOutputBuffer(index, info.size > 0)
            }
        }

        session.video.soTimeout = 10000
        while (!session.video.isClosed) {
            val size = input.readInt()
            require(size in 1..MAX_FRAME) { "Invalid H.264 frame size $size" }
            var index: Int
            do {
                if (session.video.isClosed) return
                renderAvailable()
                index = codec.dequeueInputBuffer(10000)
            } while (index < 0)
            val buffer = checkNotNull(codec.getInputBuffer(index))
            require(size <= buffer.remaining()) { "Frame exceeds decoder input buffer" }
            val frame = ByteArray(size)
            input.readFully(frame)
            buffer.put(frame)
            codec.queueInputBuffer(index, 0, size, System.nanoTime() / 1000, 0)
            renderAvailable()
        }
    }

    fun sendTouchEvent(action: Int, x: Float, y: Float, width: Int, height: Int) {
        val session = current ?: return
        if (!session.input.isConnected) return
        session.writer.execute {
            try {
                session.input.getOutputStream().write("$action,$x,$y,$width,$height\n".toByteArray())
            } catch (_: java.io.IOException) {
                session.input.close()
            }
        }
    }

    private fun finishSession(session: Session) {
        current = null
        session.close()
        stopForeground(STOP_FOREGROUND_REMOVE)
    }

    fun disconnect() {
        current?.let(::finishSession)
        statusCallback?.invoke(State.DISCONNECTED, "Disconnected")
    }

    override fun onDestroy() {
        disconnect()
        super.onDestroy()
    }

    companion object {
        private const val MAX_FRAME = 4 * 1024 * 1024
    }
}
