package com.aegis.target

import android.app.Activity
import android.os.Bundle
import android.widget.TextView

/**
 * T14 (A11, statik): "Debug" adlı, izin korumasız exported Activity — girişi atlayarak notları gösterir.
 * T10 (A11'de eklendi, A12'de doğrulanır): `user_id` extra'sı olmadan başlatılınca NullPointerException.
 */
class ExportedDebugActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val userId = intent.getStringExtra("user_id")!! // T10
        setContentView(
            TextView(this).apply {
                text = "debug: user=$userId notes=${NotesRepo.notes.joinToString { it.title }}"
            },
        )
    }
}
