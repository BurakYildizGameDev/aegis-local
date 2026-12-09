package com.aegis.target

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId

/**
 * A-Faz 0: boş iskelet. Ekranlar ve enjekte hatalar (T01–T18) ilgili fazlarda eklenir
 * (bkz. Doküman 4, Ek A — AegisTarget hata takvimi).
 *
 * `testTagsAsResourceId = true` kökte bir kez açılır: böylece tüm `Modifier.testTag`'ler
 * uiautomator ağacında `resource-id` olarak görünür (paket öneki olmadan, ör. "title").
 */
class MainActivity : ComponentActivity() {
    @OptIn(ExperimentalComposeUiApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                Scaffold(modifier = Modifier.semantics { testTagsAsResourceId = true }) { padding ->
                    Text(
                        text = "AegisTarget",
                        modifier = Modifier
                            .padding(padding)
                            .testTag("title"),
                    )
                }
            }
        }
    }
}
