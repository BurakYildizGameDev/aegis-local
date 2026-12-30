package com.aegis.target

import android.app.Activity
import android.os.Bundle
import android.widget.Button
import android.widget.Toast

/**
 * BİLEREK HATALI — **X14** (Faz 29d): ad alanının durumu saklanmaz (`saveEnabled="false"`). Arka planda
 * kapatılan ya da yeniden kurulan ekran boş döner → STAB-STATE-001.
 */
class ProfileActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_profile)
        findViewById<Button>(R.id.profile_save).setOnClickListener {
            Toast.makeText(this, R.string.saved, Toast.LENGTH_SHORT).show()
        }
    }
}
