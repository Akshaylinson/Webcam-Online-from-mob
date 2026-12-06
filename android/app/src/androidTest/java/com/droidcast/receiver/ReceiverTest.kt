package com.droidcast.receiver

import android.content.Intent
import android.os.SystemClock
import android.view.MotionEvent
import android.view.WindowManager
import android.view.View
import android.widget.Button
import android.widget.EditText
import androidx.test.platform.app.InstrumentationRegistry
import java.io.DataOutputStream
import java.net.InetAddress
import java.net.ServerSocket
import org.junit.Assert.assertFalse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ReceiverTest {
    @Test
    fun idleDesktopPresentsOneFrameAndForwardsDrag() {
        val instrument = InstrumentationRegistry.getInstrumentation()
        val context = instrument.targetContext
        // One Annex B access unit with SPS, PPS and a black 320x240 IDR.
        val frame = instrument.context.assets.open("black-320x240.h264").use { it.readBytes() }
        val intent = Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            .putExtra("width", 320).putExtra("height", 240)
        val activity = instrument.startActivitySync(intent) as MainActivity
        val loopback = InetAddress.getByName("127.0.0.1")
        try {
            ServerSocket(0, 1, loopback).use { video ->
                ServerSocket(0, 1, loopback).use { input ->
                    video.soTimeout = 8000
                    input.soTimeout = 8000
                    instrument.runOnMainSync {
                        val connect = activity.findViewById<Button>(R.id.btnConnect)
                        if (connect.text == activity.getString(R.string.disconnect)) connect.performClick()
                        activity.findViewById<EditText>(R.id.etPort).setText(video.localPort.toString())
                        activity.findViewById<EditText>(R.id.etInputPort).setText(input.localPort.toString())
                        connect.performClick()
                    }
                    video.accept().use { stream ->
                        input.accept().use { touches ->
                            val output = DataOutputStream(stream.getOutputStream())
                            output.writeInt(frame.size)
                            output.write(frame)
                            val deadline = SystemClock.elapsedRealtime() + 5000
                            var playing = false
                            while (!playing && SystemClock.elapsedRealtime() < deadline) {
                                instrument.runOnMainSync {
                                    playing = activity.findViewById<View>(R.id.overlayUi).visibility == View.GONE
                                }
                                SystemClock.sleep(20)
                            }
                            assertTrue("First frame should render with the socket idle", playing)
                            // Exceed the old read timeout while no new access units arrive.
                            SystemClock.sleep(11_000)
                            instrument.runOnMainSync {
                                assertTrue(activity.window.attributes.flags and
                                    WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON != 0)
                                val surface = activity.findViewById<View>(R.id.surfaceView)
                                val start = SystemClock.uptimeMillis()
                                for (action in listOf(MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE, MotionEvent.ACTION_UP)) {
                                    val event = MotionEvent.obtain(start, SystemClock.uptimeMillis(), action, 20f, 25f, 0)
                                    surface.dispatchTouchEvent(event)
                                    event.recycle()
                                }
                                assertEquals(View.GONE, activity.findViewById<View>(R.id.overlayUi).visibility)
                            }
                            touches.soTimeout = 2000
                            val lines = touches.getInputStream().bufferedReader()
                            assertEquals(listOf("1", "2", "0"), List(3) { lines.readLine().substringBefore(',') })
                            instrument.runOnMainSync {
                                activity.findViewById<Button>(R.id.btnConnect).performClick()
                                assertFalse(activity.window.attributes.flags and
                                    WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON != 0)
                            }
                            stream.soTimeout = 2000
                            assertEquals(-1, stream.getInputStream().read())
                        }
                    }
                }
            }
        } finally {
            instrument.runOnMainSync { activity.finish() }
        }
    }
}
