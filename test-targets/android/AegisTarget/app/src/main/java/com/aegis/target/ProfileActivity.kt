package com.aegis.target

import android.app.Activity
import android.os.Bundle
import android.view.KeyEvent
import android.widget.Button
import android.widget.ImageButton
import android.widget.Toast

/**
 * BİLEREK HATALI — **X14** (Faz 29d): ad alanının durumu saklanmaz (`saveEnabled="false"`). Arka planda
 * kapatılan ya da yeniden kurulan ekran boş döner → STAB-STATE-001.
 * **X16** (Faz 34): fotoğraf düğmesinin adı yok → UX-A11Y-001. **X17** (Faz 34): bilgi düğmesi 32 dp → UX-A11Y-002.
 * **X18** (Faz 36): ses artırma tuşu çökertir → STAB-CRASH-001.
 */
class ProfileActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_profile)
        findViewById<Button>(R.id.profile_save).setOnClickListener {
            Toast.makeText(this, R.string.saved, Toast.LENGTH_SHORT).show()
        }
        findViewById<ImageButton>(R.id.profile_photo).setOnClickListener {
            Toast.makeText(this, R.string.profile_photo_text, Toast.LENGTH_SHORT).show()
        }
        findViewById<ImageButton>(R.id.profile_info).setOnClickListener {
            Toast.makeText(this, R.string.profile_info_text, Toast.LENGTH_SHORT).show()
        }
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent?): Boolean {
        if (keyCode == KeyEvent.KEYCODE_VOLUME_UP) {
            throw IllegalStateException("volume shortcut without a photo")
        }
        return super.onKeyDown(keyCode, event)
    }
}
