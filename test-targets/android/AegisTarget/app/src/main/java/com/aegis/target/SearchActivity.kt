package com.aegis.target

import android.app.Activity
import android.os.Bundle
import android.text.Html
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.TextView

/**
 * Sunucuda not arama (A-Faz 13). X11 ve X12 sunucudadır (`test-targets/backend`), X13 istemcide:
 * - **X11** `GET /search?q=` SQL'i birleştirir, tırnaklı girdide veritabanı hatasını 500 gövdesinde döndürür.
 * - **X12** `GET /search/page?q=` girdiyi HTML'e kodlamadan yazar.
 * - **X13** (A-Faz 14) istek başarısız olunca yüklenme göstergesi kapanmaz → NET-CHAOS-002.
 */
class SearchActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_search)
        val query = findViewById<EditText>(R.id.search_query)
        val result = findViewById<TextView>(R.id.search_result)
        val progress = findViewById<ProgressBar>(R.id.search_progress)
        findViewById<Button>(R.id.search_button).setOnClickListener {
            progress.visibility = View.VISIBLE
            Backend.search(this, query.text.toString()) { page ->
                if (isDestroyed || page == null) return@search // X13: gösterge açık kalıyor, kullanıcı hata görmüyor
                progress.visibility = View.INVISIBLE
                result.text = Html.fromHtml(page, Html.FROM_HTML_MODE_COMPACT)
            }
        }
    }
}
