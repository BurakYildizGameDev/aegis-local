package com.aegis.target

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.unit.dp

/** NativeScreen (TDD-2 §15.1). BİLEREK HATALI (T04): girdi "boom" ise JNI tarafı abort() çağırır. */
class NativeActivity : ComponentActivity() {
    @OptIn(ExperimentalComposeUiApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                var text by remember { mutableStateOf("") }
                var result by remember { mutableStateOf("") }
                Column(Modifier.semantics { testTagsAsResourceId = true }.padding(24.dp)) {
                    OutlinedTextField(
                        value = text,
                        onValueChange = { text = it },
                        label = { Text("Native test") },
                        modifier = Modifier.fillMaxWidth().testTag("native_input"),
                    )
                    Button(
                        onClick = { result = "uzunluk: ${NativeLib.check(text)}" },
                        modifier = Modifier.testTag("native_run"),
                    ) { Text("Çalıştır") }
                    Text(result, Modifier.testTag("native_result"))
                }
            }
        }
    }
}
