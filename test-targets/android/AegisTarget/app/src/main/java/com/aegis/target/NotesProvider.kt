package com.aegis.target

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri

/**
 * İzin korumasız exported ContentProvider (A11 statik: STATIC-AND-007; A12: CMP-PROV-001 veri döndürüyor).
 * `content://com.aegis.target.notes/notes` → tüm notlar (id, title, body).
 */
class NotesProvider : ContentProvider() {
    override fun onCreate(): Boolean = true

    override fun query(
        uri: Uri,
        projection: Array<out String>?,
        selection: String?,
        selectionArgs: Array<out String>?,
        sortOrder: String?,
    ): Cursor {
        val cursor = MatrixCursor(arrayOf("_id", "title", "body"))
        NotesRepo.notes.forEach { cursor.addRow(arrayOf<Any>(it.id, it.title, it.body)) }
        return cursor
    }

    override fun getType(uri: Uri): String = "vnd.android.cursor.dir/vnd.com.aegis.target.note"

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int = 0

    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int = 0
}
