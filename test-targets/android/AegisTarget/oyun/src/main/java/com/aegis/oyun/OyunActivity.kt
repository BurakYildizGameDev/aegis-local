package com.aegis.oyun

import android.app.Activity
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.os.Bundle
import android.os.SystemClock
import android.view.MotionEvent
import android.view.SurfaceHolder
import android.view.SurfaceView
import kotlin.math.sin

/** Düğmelerini sisteme bildirmeyen, sürekli çizen küçük oyun. Hata, süreç başladıktan bir süre sonra ortaya çıkar. */
class OyunActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(OyunView(this))
    }

    @Deprecated("Oyun geri tuşunu kendisi yutar")
    override fun onBackPressed() = Unit
}

private const val DONMA_MS = 75_000L
private const val SIYAH_MS = 30_000L
private const val KARE_MS = 50L
private val BASLANGIC = SystemClock.elapsedRealtime()

private class OyunView(context: Context) : SurfaceView(context), SurfaceHolder.Callback {
    private val kalem = Paint(Paint.ANTI_ALIAS_FLAG)

    @Volatile
    private var secili = -1

    @Volatile
    private var calisiyor = false
    private var cizici: Thread? = null

    init {
        holder.addCallback(this)
    }

    override fun surfaceCreated(holder: SurfaceHolder) {
        calisiyor = true
        cizici = Thread { dongu(holder) }.also { it.start() }
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) = Unit

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        calisiyor = false
        cizici?.join()
    }

    private fun dongu(holder: SurfaceHolder) {
        while (calisiyor) {
            val gecen = SystemClock.elapsedRealtime() - BASLANGIC
            // Donma: ana iş parçacığı dokunuşları almayı sürdürür (ANR olmaz), yalnız çizim durur.
            val dondu = BuildConfig.HATA == "donma" && gecen > DONMA_MS
            if (!dondu) {
                val tuval = holder.lockCanvas() ?: return
                try {
                    if (BuildConfig.HATA == "siyah" && gecen > SIYAH_MS) tuval.drawColor(Color.BLACK) else ciz(tuval, gecen)
                } finally {
                    holder.unlockCanvasAndPost(tuval)
                }
            }
            Thread.sleep(KARE_MS)
        }
    }

    private fun ciz(tuval: Canvas, gecen: Long) {
        val en = tuval.width.toFloat()
        val boy = tuval.height.toFloat()
        tuval.drawColor(Color.rgb(20, 40, 70))
        for (i in 0 until DUGME) {
            val ust = boy * (0.3f + 0.13f * i)
            kalem.color = if (i == secili) Color.rgb(240, 120, 40) else Color.rgb(230, 200, 60)
            tuval.drawRect(en * 0.2f, ust, en * 0.8f, ust + boy * 0.08f, kalem)
            kalem.color = Color.BLACK
            kalem.textSize = boy * 0.03f
            tuval.drawText("Bölüm ${i + 1}", en * 0.4f, ust + boy * 0.05f, kalem)
        }
        kalem.color = Color.WHITE
        tuval.drawCircle(en * (0.5f + 0.3f * sin(gecen / 600f)), boy * 0.18f, boy * 0.02f, kalem)
    }

    @Suppress("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.action == MotionEvent.ACTION_DOWN) {
            secili = (0 until DUGME).firstOrNull { event.y / height in (0.3f + 0.13f * it)..(0.38f + 0.13f * it) } ?: -1
        }
        return true
    }

    private companion object {
        const val DUGME = 4
    }
}
