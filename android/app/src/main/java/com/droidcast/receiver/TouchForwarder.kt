package com.droidcast.receiver

import android.annotation.SuppressLint
import android.view.MotionEvent
import android.view.SurfaceView

@SuppressLint("ClickableViewAccessibility")
class TouchForwarder(surface: SurfaceView, send: (Int, Float, Float, Int, Int) -> Unit) {
    init {
        var pointer = -1
        surface.setOnTouchListener { view, event ->
            val action = event.actionMasked
            if (action == MotionEvent.ACTION_DOWN) pointer = event.getPointerId(0)
            val index = event.findPointerIndex(pointer)
            if (index >= 0) {
                val code = when (action) {
                    MotionEvent.ACTION_DOWN -> 1
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> 0
                    MotionEvent.ACTION_POINTER_UP -> if (index == event.actionIndex) 0 else null
                    MotionEvent.ACTION_MOVE -> 2
                    else -> null
                }
                if (code != null) {
                    // For MOVE, send all historical positions Android batched since
                    // the last event — this gives smooth sub-frame drag tracking.
                    if (code == 2) {
                        for (h in 0 until event.historySize) {
                            send(2, event.getHistoricalX(index, h),
                                    event.getHistoricalY(index, h), view.width, view.height)
                        }
                    }
                    send(code, event.getX(index), event.getY(index), view.width, view.height)
                    if (code == 0) pointer = -1
                }
            }
            true
        }
    }
}
