package com.droidcast.receiver

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaFormat
import android.os.Build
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
import java.io.IOException
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.LinkedBlockingDeque
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread

class StreamService : Service() {
    enum class State { CONNECTING, CONNECTED, DISCONNECTED, ERROR }
    inner class LocalBinder : Binder() {
        val service get() = this@StreamService
    }

    var statusCallback: ((State, String) -> Unit)? = null
    private val main = Handler(Looper.getMainLooper())
    private var current: Session? = null
    // Release the previous codec before configuring another surface on reconnect.
    private val streams = ThreadPoolExecutor(0, 1, 1, TimeUnit.SECONDS, LinkedBlockingQueue<Runnable>()) {
        task -> Thread(task, "droidcast-stream")
    }

    // Each worker owns its sockets and decoder. Late callbacks from a previous
    // surface or connection must never change the state of the current one.
    private data class Touch(val action: Int, val line: String)

    private class Session {
        val video = Socket()
        val input = Socket()
        val touches = LinkedBlockingDeque<Touch>(128)
        @Volatile var writer: Thread? = null

        fun startWriter() {
            writer = thread(name = "droidcast-input") {
                try {
                    val out = input.getOutputStream().buffered(8192)
                    while (!input.isClosed) {
                        val touch = touches.takeFirst()
                        out.write(touch.line.toByteArray())
                        // Flush immediately on press/release so the host sees
                        // button state without waiting for the next MOVE batch.
                        if (touch.action != 2) out.flush()
                        // Drain all pending MOVEs in one flush to avoid per-packet overhead.
                        else if (touches.none { it.action != 2 }) out.flush()
                    }
                } catch (_: InterruptedException) {
                } catch (e: IOException) {
                    if (!input.isClosed) Log.w("Droidcast", "Touch connection ended", e)
                } finally {
                    input.close()
                }
            }
        }

        fun close() {
            video.close()
            input.close()
            writer?.interrupt()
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
        streams.execute {
            if (session.video.isClosed) return@execute
            var codec: MediaCodec? = null
            try {
                session.video.connect(InetSocketAddress("127.0.0.1", port), 3000)
                try {
                    session.input.connect(InetSocketAddress("127.0.0.1", inputPort), 1500)
                    session.input.tcpNoDelay = true
                    session.startWriter()
                } catch (e: Exception) {
                    Log.w("Droidcast", "Touch connection unavailable", e)
                }
                val decoder = configureDecoder(surface, width, height)
                codec = decoder
                var presented = false
                decoder.setOnFrameRenderedListener({ _, _, _ ->
                    if (!presented && current === session) {
                        presented = true
                        Log.i("Droidcast", "First desktop frame rendered (${width}x${height})")
                        statusCallback?.invoke(State.CONNECTED, "Connected")
                    }
                }, main)
                decode(session, decoder)
            } catch (e: Exception) {
                main.post {
                    if (current === session) {
                        val ended = e is EOFException
                        finishSession(session)
                        val msg = if (ended) "Desktop stream ended" else "Stream failed: ${e.localizedMessage ?: e.javaClass.simpleName}"
                        Log.i("Droidcast", msg)
                        statusCallback?.invoke(if (ended) State.DISCONNECTED else State.ERROR, msg)
                    }
                }
            } finally {
                codec?.release()
            }
        }
    }

    private fun configureDecoder(surface: Surface, width: Int, height: Int): MediaCodec {
        val mime = MediaFormat.MIMETYPE_VIDEO_AVC
        val candidates = MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos.filter {
            !it.isEncoder && mime in it.supportedTypes
        }
        val preferred = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q)
            candidates.sortedByDescending { it.isHardwareAccelerated } else candidates
        for (info in preferred) {
            val caps = info.getCapabilitiesForType(mime)
            if (!caps.videoCapabilities.isSizeSupported(width, height)) continue
            val format = MediaFormat.createVideoFormat(mime, width, height)
            format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, MAX_FRAME)
            val lowLatency = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
                caps.isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_LowLatency)
            // Some vendor decoders advertise combinations they refuse at configure time.
            for (attempt in 0..(if (lowLatency) 1 else 0)) {
                var codec: MediaCodec? = null
                try {
                    if (lowLatency && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        format.setInteger(MediaFormat.KEY_LOW_LATENCY, if (attempt == 0) 1 else 0)
                    }
                    codec = MediaCodec.createByCodecName(info.name)
                    codec.configure(format, surface, null, 0)
                    codec.start()
                    Log.i("Droidcast", "Using AVC decoder ${info.name}, low latency=${lowLatency && attempt == 0}")
                    return codec
                } catch (e: Exception) {
                    codec?.release()
                    Log.w("Droidcast", "Could not start ${info.name} at ${width}x${height}", e)
                }
            }
        }
        error("No decoder could play ${width}×${height}. Choose a smaller desktop resolution.")
    }

    private fun decode(session: Session, codec: MediaCodec) {
        val input = DataInputStream(session.video.getInputStream().buffered())
        val rendering = AtomicBoolean(true)
        val renderError = AtomicReference<Exception>()
        // A finished picture must reach the display even when the desktop stops
        // changing and the network reader is waiting for the next access unit.
        val output = thread(name = "droidcast-render") {
            val info = MediaCodec.BufferInfo()
            try {
                while (rendering.get()) {
                    val index = codec.dequeueOutputBuffer(info, 250_000)
                    if (index >= 0) codec.releaseOutputBuffer(index, info.size > 0)
                }
            } catch (e: Exception) {
                renderError.set(e)
                session.video.close()
            }
        }
        try {
            session.video.soTimeout = 30_000
            var frame = ByteArray(64 * 1024)
            while (!session.video.isClosed) {
                val size = input.readInt()
                require(size in 1..MAX_FRAME) { "Invalid H.264 frame size $size" }
                if (size > frame.size) frame = ByteArray(size)
                input.readFully(frame, 0, size)
                var index: Int
                do {
                    if (session.video.isClosed) return
                    index = codec.dequeueInputBuffer(50_000)
                } while (index < 0)
                val buffer = checkNotNull(codec.getInputBuffer(index))
                require(size <= buffer.remaining()) { "Frame exceeds decoder input buffer" }
                buffer.put(frame, 0, size)
                codec.queueInputBuffer(index, 0, size, System.nanoTime() / 1000, 0)
            }
        } finally {
            rendering.set(false)
            output.join()
            renderError.get()?.let { throw it }
        }
    }

    fun sendTouchEvent(action: Int, x: Float, y: Float, width: Int, height: Int) {
        val session = current ?: return
        if (!session.input.isConnected || session.input.isClosed) return
        val queue = session.touches
        if (!queue.offerLast(Touch(action, "$action,$x,$y,$width,$height\n")) && action != 2) {
            session.input.close()
            session.writer?.interrupt()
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
        streams.shutdown()
        super.onDestroy()
    }

    companion object {
        private const val MAX_FRAME = 4 * 1024 * 1024
    }
}
