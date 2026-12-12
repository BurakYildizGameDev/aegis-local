package com.aegis.target

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.WebView

/**
 * `notes://open/<id>` deep link'i: notu açmak için ana ekrana yönlendirir.
 * T11 (A11'de eklendi, A12'de doğrulanır): sayısal olmayan kimlik (`notes://open/abc`) →
 * NumberFormatException (doğrulama yok).
 * X02 (A12): `?redirect=<adres>` doğrulanmadan dış uygulamada (tarayıcı) açılır → açık yönlendirme.
 * X03 (A12): `?url=<adres>` doğrulanmadan uygulama içi WebView'e yüklenir → açık yönlendirme.
 */
class DeepLinkActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val link = intent.data
        link?.getQueryParameter("redirect")?.let {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(it))) // X02
            finish()
            return
        }
        link?.getQueryParameter("url")?.let {
            setContentView(WebView(this).apply { loadUrl(it) }) // X03
            return
        }
        val id = link?.lastPathSegment?.toInt() // T11
        startActivity(Intent(this, MainActivity::class.java).putExtra("note_id", id ?: -1))
        finish()
    }
}
