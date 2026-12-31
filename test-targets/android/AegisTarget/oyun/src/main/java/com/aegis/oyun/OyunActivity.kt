package com.aegis.oyun

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.os.Bundle
import android.os.SystemClock
import android.view.MotionEvent
import android.view.SurfaceHolder
import android.view.SurfaceView
import java.io.File
import java.io.IOException
import kotlin.math.sin
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/** Düğmelerini sisteme bildirmeyen, sürekli çizen küçük oyun. Hata, süreç başladıktan bir süre sonra ortaya çıkar. */
class OyunActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (BuildConfig.HATA == "yavas" && ilkEkran) Thread.sleep(YAVAS_MS)
        ilkEkran = false
        Kayit.ac(filesDir)
        setContentView(OyunView(this))
    }

    override fun onPause() {
        super.onPause()
        Kayit.yaz(filesDir)
    }

    @Deprecated("Oyun geri tuşunu kendisi yutar")
    override fun onBackPressed() = Unit
}

/** Gelen yayını sessizce kabul eder. */
class OdulReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = Unit
}

/** İlerleme kaydı. Bozuk sürüm dosyayı önce boşaltır, içeriği çok sonra yazar: arada kapatılırsa kayıt kaybolur. */
private object Kayit {
    private const val GECIKME_MS = 60_000L
    private var bolumler = emptyList<Int>()

    private fun metin() = JSONObject().put("bolumler", JSONArray(bolumler)).toString()

    fun ac(klasor: File) {
        val dosya = File(klasor, "ilerleme.json")
        bolumler = try {
            val dizi = JSONObject(dosya.readText()).getJSONArray("bolumler")
            List(dizi.length()) { dizi.getInt(it) }
        } catch (_: IOException) {
            bolumler // ilk açılış
        } catch (_: JSONException) {
            emptyList() // kayıt bozuk: oyun baştan başlar
        }
        guvenliYaz(dosya)
    }

    /** Oyuncu dokundu: bölümler açılır ve kaydedilir. Kayıt yitince oyun yeniden dokunulana kadar boş kalır. */
    fun ilerle(klasor: File) {
        bolumler = List(40) { it }
        guvenliYaz(File(klasor, "ilerleme.json"))
    }

    private fun guvenliYaz(dosya: File) {
        val yeni = File(dosya.path + ".tmp")
        yeni.writeText(metin())
        yeni.renameTo(dosya)
    }

    fun yaz(klasor: File) {
        val dosya = File(klasor, "ilerleme.json")
        val icerik = metin()
        if (BuildConfig.HATA == "kayit") {
            dosya.writeText("")
            Thread {
                Thread.sleep(GECIKME_MS)
                dosya.writeText(icerik)
            }.start()
        } else {
            guvenliYaz(dosya)
        }
    }
}

private const val DONMA_MS = 75_000L
private const val SIYAH_MS = 30_000L
private const val KARE_MS = 50L
private const val YAVAS_MS = 7_000L
private var ilkEkran = true // süreç başına bir kez: yalnız soğuk açılış yavaşlar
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
            Kayit.ilerle(context.filesDir)
            secili = (0 until DUGME).firstOrNull { event.y / height in (0.3f + 0.13f * it)..(0.38f + 0.13f * it) } ?: -1
        }
        return true
    }

    private companion object {
        const val DUGME = 4
    }
}
