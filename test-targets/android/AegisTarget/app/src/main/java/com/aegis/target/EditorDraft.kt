package com.aegis.target

import androidx.lifecycle.ViewModel

/**
 * Düzenleyici taslağı (A-Faz 8). BİLEREK HATALI — **T16**: taslak Activity'ye bağlı bir ViewModel'de
 * `lateinit` tutulur ve yalnızca listeden "yeni not"/not açılırken atanır. ViewModel döndürmede hayatta
 * kalır (T03 etkilenmez) ama **süreç ölümünde** sıfırdan oluşur; sistem `EditorFragment`'ı kayıtlı
 * durumdan geri yüklediğinde taslak atanmamıştır → `UninitializedPropertyAccessException`.
 */
class EditorDraftModel : ViewModel() {
    lateinit var draft: Draft
}

data class Draft(val noteId: Int?, val label: String)
