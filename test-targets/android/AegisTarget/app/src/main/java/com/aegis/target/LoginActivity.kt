package com.aegis.target

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.util.Log
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView

/**
 * Klasik View ekranı (TDD-2 §15.1). A-Faz 6: giriş zorunlu (`Session`); oturum açıksa doğrudan not
 * listesine geçer. Her deneme backend'e de gider (`Backend.login`, A-Faz 13; T09).
 *
 * **T07 (A-Faz 7, bilerek eklenmiş hata):** her giriş denemesi, doğrulamadan ÖNCE e-posta ve parolayla
 * birlikte `Log.d`'ye yazılır → PRIV-LOG-001.
 */
class LoginActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Session.isLoggedIn(this)) {
            openMain()
            return
        }
        setContentView(R.layout.activity_login)
        val error = findViewById<TextView>(R.id.login_error)
        findViewById<Button>(R.id.login_button).setOnClickListener {
            val email = findViewById<EditText>(R.id.email).text.toString()
            val password = findViewById<EditText>(R.id.password).text.toString()
            Log.d(TAG, "login $email $password") // T07: parola loga
            Backend.login(this, email, password) // T09: düz HTTP
            if (Session.login(this, email, password)) {
                openMain()
            } else {
                error.visibility = View.VISIBLE
            }
        }
    }

    private companion object {
        const val TAG = "AegisLogin"
    }

    private fun openMain() {
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }
}
