package com.aegis.target

import androidx.compose.runtime.mutableStateListOf

data class Note(val id: Int, val title: String, val body: String)

/** Bellek içi not deposu (backend bağlantısı A-Faz 13'te). Compose listesi bu durumu izler. */
object NotesRepo {
    val notes = mutableStateListOf(
        Note(1, "Alışveriş listesi", "süt, ekmek"),
        Note(2, "Toplantı notları", "salı 10:00"),
    )

    fun find(id: Int): Note? = notes.firstOrNull { it.id == id }

    fun save(id: Int?, title: String, body: String) {
        val index = notes.indexOfFirst { it.id == id }
        if (index >= 0) {
            notes[index] = Note(notes[index].id, title, body)
        } else {
            notes.add(Note((notes.maxOfOrNull { it.id } ?: 0) + 1, title, body))
        }
    }

    fun clear() = notes.clear()
}
