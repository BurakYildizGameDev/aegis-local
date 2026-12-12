package com.aegis.target

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/**
 * `notes://open/<id>` deep link'i: notu açmak için ana ekrana yönlendirir.
 * T11 (A11'de eklendi, A12'de doğrulanır): sayısal olmayan kimlik (`notes://open/abc`) →
 * NumberFormatException (doğrulama yok).
 */
class DeepLinkActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val id = intent.data?.lastPathSegment?.toInt() // T11
        startActivity(Intent(this, MainActivity::class.java).putExtra("note_id", id ?: -1))
        finish()
    }
}
