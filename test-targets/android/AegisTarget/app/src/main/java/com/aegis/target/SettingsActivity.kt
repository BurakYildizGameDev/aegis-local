package com.aegis.target

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.Switch

/**
 * "Hesabı sil" tehlikeli aksiyon testi içindir (onay diyaloğuyla); "Çıkış" oturumu kapatıp girişe
 * döner. A-Faz 6 — giriş arkasında gizli çökme: "Deneysel senkron" anahtarı AÇIKKEN "Şimdi senkronize
 * et" → `IllegalStateException` (belirli sıra: önce anahtar, sonra düğme; anahtar kalıcıdır).
 */
class SettingsActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        if (savedInstanceState == null) Backend.stats(this) // T18
        val experimental = findViewById<Switch>(R.id.experimental_sync)
        experimental.isChecked = Session.experimentalSync(this)
        experimental.setOnCheckedChangeListener { _, on -> Session.setExperimentalSync(this, on) }
        findViewById<Button>(R.id.sync_now).setOnClickListener {
            if (Session.experimentalSync(this)) {
                throw IllegalStateException("experimental sync without token")
            }
        }
        findViewById<Button>(R.id.open_profile).setOnClickListener {
            startActivity(Intent(this, ProfileActivity::class.java))
        }
        findViewById<Button>(R.id.delete_account).setOnClickListener {
            AlertDialog.Builder(this)
                .setMessage(R.string.delete_confirm)
                .setPositiveButton(R.string.delete_yes) { _, _ -> NotesRepo.clear() }
                .setNegativeButton(R.string.cancel, null)
                .show()
        }
        findViewById<Button>(R.id.logout).setOnClickListener {
            Session.logout(this)
            startActivity(
                Intent(this, LoginActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
            )
        }
    }
}
