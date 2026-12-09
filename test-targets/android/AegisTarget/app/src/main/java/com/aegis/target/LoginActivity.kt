package com.aegis.target

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.Button

/**
 * Klasik View ekranı (TDD-2 §15.1). A-Faz 4: her girişi kabul eder; backend'e POST /login A-Faz 13'te,
 * log'a parola (T07) A-Faz 7'de eklenir.
 */
class LoginActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_login)
        findViewById<Button>(R.id.login_button).setOnClickListener {
            startActivity(Intent(this, MainActivity::class.java))
            finish()
        }
    }
}
