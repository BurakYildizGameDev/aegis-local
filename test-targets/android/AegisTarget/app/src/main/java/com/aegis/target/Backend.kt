package com.aegis.target

import android.content.Context
import android.os.Handler
import android.util.Log
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.net.URLEncoder
import java.util.concurrent.Executors

/**
 * Test backend'i ile konuşan ince istemci (A-Faz 13; `test-targets/backend`). Uygulama backend olmadan
 * da çalışır: istekler arka planda gider, hata yalnızca loglanır ve ekranı etkilemez.
 *
 * - **T09 (bilerek eklenmiş hata):** giriş isteği parolayla birlikte düz HTTP'den gider → NET-CLEAR-002.
 * - Notlar HTTPS'ten okunur. Sertifikaya güvenilmezse (release build + proxy) istek el sıkışmada düşer.
 *
 * Adresler emülatörde `adb reverse` ile, proxy açıkken proxy üzerinden bilgisayardaki backend'e ulaşır.
 */
object Backend {
    private const val TAG = "AegisBackend"
    // `direct` çeşidi proxy ayarını yok sayan uygulamaları (ör. Flutter) temsil eder: A13.4, WireGuard.
    private val HOST = if (BuildConfig.DIRECT_BACKEND) "10.0.2.2" else "127.0.0.1"
    private val HTTP = "http://$HOST:8000"
    private val HTTPS = "https://$HOST:8443"
    private const val TIMEOUT_MS = 5000
    private val io = Executors.newSingleThreadExecutor()

    fun login(context: Context, email: String, password: String) {
        val app = context.applicationContext
        io.execute {
            val body = JSONObject().put("email", email).put("password", password).toString()
            val answer = request("POST", "$HTTP/login", body) ?: return@execute // T09
            runCatching { JSONObject(answer).getString("access_token") }.onSuccess { Session.setToken(app, it) }
        }
    }

    /** **T06 (bilerek eklenmiş hata):** çağıran her dokunuşta çağırır; istek kimliği de yok. */
    fun createNote(context: Context, title: String, body: String) {
        val app = context.applicationContext
        io.execute {
            val token = Session.token(app) ?: return@execute
            val note = JSONObject().put("title", title).put("body", body).toString()
            val created = request("POST", "$HTTPS/notes", note, token) ?: return@execute
            // Sunucudaki kayıt geri okunur (T17: sunucu bu notu başka kullanıcıya da verir).
            val id = runCatching { JSONObject(created).getInt("id") }.getOrNull() ?: return@execute
            request("GET", "$HTTPS/notes/$id", token = token)
        }
    }

    /** Ayarlar açılınca sunucu özeti okunur. T18: sunucu bu istekte kimliği hiç denetlemez. */
    fun stats(context: Context) {
        val app = context.applicationContext
        io.execute { Session.token(app)?.let { request("GET", "$HTTPS/admin/stats", token = it) } }
    }

    /** X11, X12: sunucudaki hatalı arama. `onPage` ana thread'de çağrılır; hata durumunda null. */
    fun search(context: Context, query: String, onPage: (String?) -> Unit) {
        val main = Handler(context.mainLooper)
        io.execute {
            val q = URLEncoder.encode(query, "UTF-8")
            request("GET", "$HTTPS/search?q=$q")
            val page = request("GET", "$HTTPS/search/page?q=$q")
            main.post { onPage(page) }
        }
    }

    /** Açılışta sunucudaki notların sayısını okur; `onSynced` ana thread'de çağrılır. */
    fun sync(context: Context, onSynced: (Int) -> Unit) {
        val app = context.applicationContext
        val main = Handler(context.mainLooper)
        io.execute {
            request("GET", "$HTTPS/health")
            val token = Session.token(app) ?: return@execute
            val answer = request("GET", "$HTTPS/notes", token = token) ?: return@execute
            main.post { onSynced(countNotes(answer) ?: return@post) }
        }
    }

    /**
     * **T12 (bilerek eklenmiş hata, A-Faz 14):** bozuk JSON yakalanıyor ama `items` alanının her zaman geleceği
     * varsayılıyor: alan eksik, null ya da başka tipteyse ana thread'de `JSONException` → NET-CHAOS-001.
     */
    private fun countNotes(answer: String): Int? {
        val page = runCatching { JSONObject(answer) }.getOrNull() ?: return null
        return page.getJSONArray("items").length() // T12
    }

    /** Başarılı yanıtın gövdesi; hata durumunda null. */
    private fun request(method: String, url: String, body: String? = null, token: String? = null): String? {
        var connection: HttpURLConnection? = null
        return try {
            val target = URL(url)
            connection =
                (if (BuildConfig.DIRECT_BACKEND) target.openConnection(Proxy.NO_PROXY) else target.openConnection())
                    as HttpURLConnection
            connection.requestMethod = method
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            token?.let { connection.setRequestProperty("Authorization", "Bearer $it") }
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use { it.write(body.toByteArray()) }
            }
            val ok = connection.responseCode in 200..299
            if (ok) connection.inputStream.use { it.readBytes().decodeToString() } else null
        } catch (e: IOException) {
            Log.w(TAG, "$method $url: ${e.javaClass.simpleName}: ${e.message}")
            null
        } finally {
            connection?.disconnect()
        }
    }
}
