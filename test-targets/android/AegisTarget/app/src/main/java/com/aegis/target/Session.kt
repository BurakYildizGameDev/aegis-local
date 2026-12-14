package com.aegis.target

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * Oturum ve ayarlar (A-Faz 6). Giriş zorunludur: yalnızca demo hesapları kabul edilir; oturum
 * SharedPreferences'ta tutulur, uygulama yeniden başlatılınca hatırlanır, `pm clear` ile silinir.
 * Rastgele keşif doğru parolayı tahmin edemez: giriş arkasındaki ekranlara yalnızca setup flow ile
 * ulaşılır (TDD-1 §11.2).
 *
 * A-Faz 7:
 * - **T08 (bilerek eklenmiş hata):** "beni hatırla" taslağı her denemede, doğrulamadan önce e-posta ve
 *   parolayı düz `SharedPreferences`'a (`login_draft.xml`, anahtar `pwd`) yazar → PRIV-STORE-001.
 * - **Negatif kontrol:** başarılı girişte parola ayrıca `EncryptedSharedPreferences` ("secure_prefs")
 *   içine yazılır; dosyada düz değer olmadığından bulgu ÇIKMAMALI.
 */
object Session {
    const val DEMO_EMAIL = "demo@aegis.test"
    const val DEMO_PASSWORD = "Aegis-2026"
    private const val DEMO2_EMAIL = "demo2@aegis.test" // ikinci kullanıcı (A-Faz 15, IDOR testi)
    private const val DEMO2_PASSWORD = "Aegis-2027"
    private const val PREFS = "session"
    private const val KEY_LOGGED_IN = "logged_in"
    private const val KEY_EXP_SYNC = "experimental_sync"
    private const val KEY_TOKEN = "token"
    private const val DRAFT = "login_draft"
    private const val SECURE = "secure_prefs"

    /** SyncService'in (A12) son eşitlediği hesap; yalnızca bellekte. */
    var lastSyncAccount: String? = null

    fun isLoggedIn(context: Context): Boolean = prefs(context).getBoolean(KEY_LOGGED_IN, false)

    fun login(context: Context, email: String, password: String): Boolean {
        // T08: düz metin, doğrulamadan önce
        context.getSharedPreferences(DRAFT, Context.MODE_PRIVATE).edit()
            .putString("email", email)
            .putString("pwd", password)
            .commit()
        val ok = (email.trim() to password) in setOf(DEMO_EMAIL to DEMO_PASSWORD, DEMO2_EMAIL to DEMO2_PASSWORD)
        if (ok) {
            prefs(context).edit().putBoolean(KEY_LOGGED_IN, true).apply()
            secure(context).edit().putString("password", password).commit() // negatif kontrol: şifreli
        }
        return ok
    }

    fun logout(context: Context) {
        prefs(context).edit().putBoolean(KEY_LOGGED_IN, false).remove(KEY_TOKEN).apply()
    }

    /** Backend'in verdiği erişim token'ı (A-Faz 13). */
    fun token(context: Context): String? = prefs(context).getString(KEY_TOKEN, null)

    fun setToken(context: Context, token: String) {
        prefs(context).edit().putString(KEY_TOKEN, token).apply()
    }

    fun experimentalSync(context: Context): Boolean = prefs(context).getBoolean(KEY_EXP_SYNC, false)

    fun setExperimentalSync(context: Context, on: Boolean) {
        prefs(context).edit().putBoolean(KEY_EXP_SYNC, on).apply()
    }

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    @Suppress("DEPRECATION") // security-crypto 1.1.0: kütüphane kullanımdan kaldırıldı, davranış yeterli
    private fun secure(context: Context): SharedPreferences {
        val key = MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
        return EncryptedSharedPreferences.create(
            context,
            SECURE,
            key,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }
}
