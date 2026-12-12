package com.aegis.target

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** X06 (A12): izin korumasız exported Receiver; `items` extra'sı yoksa NullPointerException. */
class ImportReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val items = intent.getStringExtra("items")!! // X06
        items.split(",").forEach { NotesRepo.save(null, it.take(80), "") }
    }
}
