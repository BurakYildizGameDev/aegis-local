package com.aegis.target

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.unit.dp

/**
 * HeavyScreen (TDD-2 §15.1). BİLEREK HATALI (T02): "Ağır işlem" ana thread'de 10 sn uyur; bu sırada
 * gelen her dokunuş 5 sn içinde işlenemez → "Input dispatching timed out" ANR'si (STAB-ANR-001).
 */
class HeavyActivity : ComponentActivity() {
    @OptIn(ExperimentalComposeUiApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                Column(Modifier.semantics { testTagsAsResourceId = true }.padding(24.dp)) {
                    Text("Ağır ekran", Modifier.testTag("heavy_title"))
                    Button(onClick = { Thread.sleep(10_000) }, modifier = Modifier.testTag("heavy_button")) {
                        Text("Ağır işlem")
                    }
                }
            }
        }
    }
}
