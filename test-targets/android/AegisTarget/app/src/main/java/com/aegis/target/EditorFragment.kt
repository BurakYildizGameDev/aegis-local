package com.aegis.target

import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.ViewModelProvider

/**
 * View tabanlı not düzenleyici. BİLEREK HATALI (expected_findings.yaml):
 * - T01: başlık 5000 karakteri geçerse Kaydet → IllegalArgumentException.
 * - T03: Kaydet 1,5 sn süren "eşzamansız" bir iş başlatır; bu sürede ekran döndürülürse fragment
 *   yeniden yaratılır, eski örnek bağlamını kaybeder ve geri çağırma `requireContext()` ile
 *   IllegalStateException fırlatır.
 * - T06 (A-Faz 13): hızlı dokununca aynı not sunucuya birden çok kez gönderilir (POST /notes).
 * - T16 (A-Faz 8): taslak `EditorDraftModel`'den okunur; süreç ölümünden sonra geri yüklenen fragment'ta
 *   `lateinit` taslak atanmamıştır → `UninitializedPropertyAccessException` (bkz. EditorDraft.kt).
 */
class EditorFragment : Fragment() {
    private val handler = Handler(Looper.getMainLooper())
    private var saving = false

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View =
        inflater.inflate(R.layout.fragment_editor, container, false)

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        val noteId = arguments?.getInt(ARG_ID, -1)?.takeIf { it >= 0 }
        val title = view.findViewById<EditText>(R.id.note_title)
        val body = view.findViewById<EditText>(R.id.note_body)
        val save = view.findViewById<Button>(R.id.save_button)
        val draft = ViewModelProvider(requireActivity())[EditorDraftModel::class.java].draft // T16
        view.tag = draft.label // ekranda görünmez: ekran kimliğini/alan çıkarımını değiştirmesin
        if (savedInstanceState == null) {
            NotesRepo.find(noteId ?: -1)?.let {
                title.setText(it.title)
                body.setText(it.body)
            }
        }
        save.setOnClickListener {
            val raw = title.text.toString()
            // T01 düzeltmesi yalnızca -PaegisFixT01=true derlemesinde (A10 `aegis diff` kabulü): uzun başlık kesilir.
            val text = if (BuildConfig.FIX_T01) raw.take(MAX_TITLE) else raw
            require(text.length <= MAX_TITLE) { "title too long: ${text.length}" } // T01
            // T06: istek her dokunuşta gider; "kaydediliyor" denetimi yalnızca yerel kaydı korur.
            Backend.createNote(requireContext(), text, body.text.toString())
            if (saving) return@setOnClickListener
            saving = true
            handler.postDelayed({
                // T03: dönüşten sonra bu örnek artık bağlı değil → requireContext() fırlatır.
                Toast.makeText(requireContext(), R.string.saved, Toast.LENGTH_SHORT).show()
                NotesRepo.save(noteId, text, body.text.toString())
                parentFragmentManager.popBackStack()
            }, SAVE_DELAY_MS)
        }
    }

    companion object {
        private const val ARG_ID = "note_id"
        private const val MAX_TITLE = 5000
        private const val SAVE_DELAY_MS = 1500L

        fun newInstance(noteId: Int?) = EditorFragment().apply {
            arguments = Bundle().apply { putInt(ARG_ID, noteId ?: -1) }
        }
    }
}
