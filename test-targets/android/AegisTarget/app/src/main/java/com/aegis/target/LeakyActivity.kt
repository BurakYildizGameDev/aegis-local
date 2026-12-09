package com.aegis.target

import android.app.Activity
import android.os.Bundle
import android.widget.TextView

/**
 * BİLEREK HATALI (T05): her açılışta kendini statik listeye ekler; geri dönülse de Activity
 * toplanamaz → `dumpsys meminfo` "Activities" sayısı her ziyaretle artar (PERF-MEM-002).
 */
class LeakyActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        leaked.add(this)
        setContentView(
            TextView(this).apply {
                id = R.id.leaky_text
                text = getString(R.string.leaky_text, leaked.size)
                textSize = 20f
                setPadding(48, 160, 48, 48)
            },
        )
    }

    companion object {
        private val leaked = mutableListOf<Activity>()
    }
}
