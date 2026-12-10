package com.aegis.target

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView

/**
 * Klasik View ekranı (TDD-2 §15.1). A-Faz 6: giriş zorunlu (`Session`); oturum açıksa doğrudan not
 * listesine geçer. Backend'e POST /login A-Faz 13'te, log'a parola (T07) A-Faz 7'de eklenir.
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
            if (Session.login(this, email, password)) {
                openMain()
            } else {
                error.visibility = View.VISIBLE
            }
        }
    }

    private fun openMain() {
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }
}
