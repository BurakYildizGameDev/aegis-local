package com.aegis.target

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Negatif kontrol (A12): arka planda servis başlatır. Uygulama arka plandayken sistem bunu reddeder
 * (`IllegalStateException: Not allowed to start service`). Bileşen fazında uygulamayı arka planda tutan
 * araçtır; bu çökme bulgu olarak RAPORLANMAMALI.
 */
class RefreshReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        context.startService(Intent(context, SyncService::class.java).putExtra("account", "refresh"))
    }
}
