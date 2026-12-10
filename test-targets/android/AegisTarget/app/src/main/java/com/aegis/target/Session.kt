package com.aegis.target

import android.content.Context

/**
 * Oturum ve ayarlar (A-Faz 6). Giriş zorunludur: yalnızca demo hesabı kabul edilir; oturum
 * SharedPreferences'ta tutulur, uygulama yeniden başlatılınca hatırlanır, `pm clear` ile silinir.
 * Rastgele keşif doğru parolayı tahmin edemez: giriş arkasındaki ekranlara yalnızca setup flow ile
 * ulaşılır (TDD-1 §11.2).
 */
object Session {
    const val DEMO_EMAIL = "demo@aegis.test"
    const val DEMO_PASSWORD = "Aegis-2026"
    private const val PREFS = "session"
    private const val KEY_LOGGED_IN = "logged_in"
    private const val KEY_EXP_SYNC = "experimental_sync"

    fun isLoggedIn(context: Context): Boolean = prefs(context).getBoolean(KEY_LOGGED_IN, false)

    fun login(context: Context, email: String, password: String): Boolean {
        val ok = email.trim() == DEMO_EMAIL && password == DEMO_PASSWORD
        if (ok) prefs(context).edit().putBoolean(KEY_LOGGED_IN, true).apply()
        return ok
    }

    fun logout(context: Context) {
        prefs(context).edit().putBoolean(KEY_LOGGED_IN, false).apply()
    }

    fun experimentalSync(context: Context): Boolean = prefs(context).getBoolean(KEY_EXP_SYNC, false)

    fun setExperimentalSync(context: Context, on: Boolean) {
        prefs(context).edit().putBoolean(KEY_EXP_SYNC, on).apply()
    }

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
}
