package com.aegis.target

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.unit.dp
import androidx.core.view.isVisible
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.ViewModelProvider

/**
 * Compose not listesi (TDD-2 §15.1). `testTagsAsResourceId = true` kökte bir kez açılır: tüm
 * `Modifier.testTag`'ler uiautomator ağacında `resource-id` olarak görünür (paket öneki olmadan).
 * Not düzenleyici View tabanlı `EditorFragment`'tır (iki UI teknolojisi aynı ekranda).
 */
class MainActivity : FragmentActivity() {
    private var syncStatus by mutableStateOf("Yerel notlar") // sabit uzunlukta satır: liste yerinden oynamasın

    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    @OptIn(ExperimentalComposeUiApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        findViewById<ComposeView>(R.id.compose_root).setContent {
            MaterialTheme {
                Scaffold(
                    modifier = Modifier.semantics { testTagsAsResourceId = true },
                    floatingActionButton = {
                        FloatingActionButton(
                            onClick = { openEditor(null) },
                            modifier = Modifier.testTag("new_note"),
                        ) { Text("+") }
                    },
                ) { padding ->
                    Column(Modifier.padding(padding).fillMaxSize()) {
                        Row(Modifier.fillMaxWidth().padding(16.dp)) {
                            Text("Notlar", Modifier.weight(1f).testTag("title"), style = MaterialTheme.typography.headlineSmall)
                            TextButton(
                                onClick = { open(SearchActivity::class.java) },
                                modifier = Modifier.testTag("open_search"),
                            ) { Text("Ara") }
                            TextButton(
                                onClick = { startActivity(Intent(this@MainActivity, SettingsActivity::class.java)) },
                                modifier = Modifier.testTag("settings_button"),
                            ) { Text("Ayarlar") }
                        }
                        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp)) {
                            TextButton(
                                onClick = { open(HeavyActivity::class.java) },
                                modifier = Modifier.testTag("open_heavy"),
                            ) { Text("Ağır") }
                            TextButton(
                                onClick = { open(NativeActivity::class.java) },
                                modifier = Modifier.testTag("open_native"),
                            ) { Text("Native") }
                            TextButton(
                                onClick = { open(LeakyActivity::class.java) },
                                modifier = Modifier.testTag("open_leaky"),
                            ) { Text("Galeri") }
                            // X04: T11 çökmesine arayüzden de ulaşılır (aynı stack, tek bulgu olmalı).
                            TextButton(
                                onClick = { startActivity(Intent(Intent.ACTION_VIEW, SAMPLE_LINK, this@MainActivity, DeepLinkActivity::class.java)) },
                                modifier = Modifier.testTag("open_link"),
                            ) { Text("Örnek") }
                        }
                        Text(syncStatus, Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall)
                        LazyColumn(Modifier.fillMaxSize().testTag("notes_list")) {
                            items(NotesRepo.notes, key = { it.id }) { note ->
                                Text(
                                    text = note.title,
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clickable { openEditor(note.id) }
                                        .padding(16.dp)
                                        .testTag("note_item"),
                                )
                                HorizontalDivider()
                            }
                        }
                    }
                }
            }
        }
        // Düzenleyici açıkken alttaki liste gizlenir: örtülü öğeler erişilebilirlik ağacında görünmesin.
        val composeRoot = findViewById<ComposeView>(R.id.compose_root)
        supportFragmentManager.addOnBackStackChangedListener {
            composeRoot.isVisible = supportFragmentManager.backStackEntryCount == 0
        }
        composeRoot.isVisible = supportFragmentManager.backStackEntryCount == 0
        askNotificationPermission()
        if (savedInstanceState == null) Backend.sync(this) { syncStatus = "Eşitlendi" }
    }

    private fun askNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    private fun open(activity: Class<*>) = startActivity(Intent(this, activity))

    private fun openEditor(noteId: Int?) {
        // T16: taslak yalnızca burada atanır; süreç ölümünden sonraki geri yüklemede atanmaz.
        ViewModelProvider(this)[EditorDraftModel::class.java].draft =
            Draft(noteId, if (noteId == null) "Yeni not" else "Not #$noteId")
        supportFragmentManager.beginTransaction()
            .replace(R.id.editor_container, EditorFragment.newInstance(noteId))
            .addToBackStack("editor")
            .commit()
    }

    private companion object {
        val SAMPLE_LINK: Uri = Uri.parse("notes://open/ornek")
    }
}
