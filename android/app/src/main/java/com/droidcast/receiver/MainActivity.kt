package com.droidcast.receiver

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.ActivityInfo
import android.os.Bundle
import android.os.IBinder
import android.view.SurfaceHolder
import android.view.View
import android.view.WindowManager
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.droidcast.receiver.databinding.ActivityMainBinding
import kotlin.math.min
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity(), SurfaceHolder.Callback {
    private lateinit var binding: ActivityMainBinding
    private var service: StreamService? = null
    private var surfaceReady = false
    private var wantConnection = true
    private var state = StreamService.State.DISCONNECTED
    private var width = 1920
    private var height = 1080
    private val showControls = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() {
            binding.overlayUi.visibility = View.VISIBLE
            binding.btnConnect.requestFocus()
            isEnabled = false
        }
    }
    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            service = (binder as StreamService.LocalBinder).service
            service?.statusCallback = ::updateStatus
            startWhenReady()
        }
        override fun onServiceDisconnected(name: ComponentName) {
            service = null
            updateStatus(StreamService.State.ERROR, "Receiver stopped")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        goFullscreen()
        configureDisplay(intent)
        binding.root.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> fitSurface() }
        binding.surfaceView.holder.addCallback(this)
        bindService(Intent(this, StreamService::class.java), connection, Context.BIND_AUTO_CREATE)
        onBackPressedDispatcher.addCallback(this, showControls)
        binding.btnConnect.setOnClickListener {
            if (state == StreamService.State.CONNECTED || state == StreamService.State.CONNECTING) {
                wantConnection = false
                service?.disconnect()
            } else {
                wantConnection = true
                startWhenReady()
            }
        }
        TouchForwarder(binding.surfaceView) { action, x, y, w, h ->
            if (state == StreamService.State.CONNECTED) {
                binding.overlayUi.visibility = View.GONE
                showControls.isEnabled = true
                service?.sendTouchEvent(action, x, y, w, h)
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        service?.disconnect()
        configureDisplay(intent)
        wantConnection = true
        startWhenReady()
    }

    private fun configureDisplay(intent: Intent) {
        width = intent.getIntExtra("width", 1920).coerceAtLeast(1)
        height = intent.getIntExtra("height", 1080).coerceAtLeast(1)
        requestedOrientation = if (width >= height) ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                               else ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
        fitSurface()
    }

    private fun fitSurface() {
        val root = binding.root
        if (root.width == 0 || root.height == 0) return
        val scale = min(root.width.toDouble() / width, root.height.toDouble() / height)
        val w = (width * scale).roundToInt().coerceAtLeast(1)
        val h = (height * scale).roundToInt().coerceAtLeast(1)
        val params = binding.surfaceView.layoutParams
        if (params.width != w || params.height != h) {
            params.width = w
            params.height = h
            binding.surfaceView.layoutParams = params
        }
    }

    private fun startWhenReady() {
        if (!surfaceReady || !wantConnection) return
        val port = binding.etPort.text.toString().toIntOrNull()
        val inputPort = binding.etInputPort.text.toString().toIntOrNull()
        if (port == null || inputPort == null || port !in 1..65535 || inputPort !in 1..65535) {
            updateStatus(StreamService.State.ERROR, "Enter ports from 1 to 65535")
            return
        }
        service?.connect(binding.surfaceView.holder.surface, port, inputPort, width, height)
    }

    override fun surfaceCreated(holder: SurfaceHolder) {
        surfaceReady = true
        startWhenReady()
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {}

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        surfaceReady = false
        service?.disconnect()
    }

    private fun updateStatus(newState: StreamService.State, msg: String) {
        val awake = newState == StreamService.State.CONNECTING || newState == StreamService.State.CONNECTED
        if (awake) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        state = newState
        binding.tvStatus.text = msg
        val playing = state == StreamService.State.CONNECTED
        binding.overlayUi.visibility = if (playing) View.GONE else View.VISIBLE
        showControls.isEnabled = playing
        binding.btnConnect.setText(if (playing || state == StreamService.State.CONNECTING) R.string.disconnect else R.string.connect)
        if (playing) goFullscreen()
    }

    private fun goFullscreen() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowCompat.getInsetsController(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) goFullscreen()
    }

    override fun onDestroy() {
        binding.surfaceView.holder.removeCallback(this)
        service?.statusCallback = null
        service?.disconnect()
        unbindService(connection)
        super.onDestroy()
    }
}
