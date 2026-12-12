package com.aegis.target

import android.app.Service
import android.content.Intent
import android.os.IBinder

/** X05 (A12): izin korumasız exported Service; `account` extra'sı yoksa NullPointerException. */
class SyncService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val account = intent!!.getStringExtra("account")!! // X05
        Session.lastSyncAccount = account
        stopSelf(startId)
        return START_NOT_STICKY
    }
}
