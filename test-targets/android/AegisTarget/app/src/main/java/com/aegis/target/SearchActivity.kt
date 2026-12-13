package com.aegis.target

import android.app.Activity
import android.os.Bundle
import android.text.Html
import android.widget.Button
import android.widget.EditText
import android.widget.TextView

/**
 * Sunucuda not arama (A-Faz 13). İstemci sağlamdır; hatalar sunucudadır (`test-targets/backend`):
 * - **X11** `GET /search?q=` SQL'i birleştirir, tırnaklı girdide veritabanı hatasını 500 gövdesinde döndürür.
 * - **X12** `GET /search/page?q=` girdiyi HTML'e kodlamadan yazar.
 */
class SearchActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_search)
        val query = findViewById<EditText>(R.id.search_query)
        val result = findViewById<TextView>(R.id.search_result)
        findViewById<Button>(R.id.search_button).setOnClickListener {
            Backend.search(this, query.text.toString()) { page ->
                if (isDestroyed) return@search
                result.text = page?.let { Html.fromHtml(it, Html.FROM_HTML_MODE_COMPACT) } ?: getString(R.string.search_failed)
            }
        }
    }
}
