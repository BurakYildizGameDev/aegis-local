package com.aegis.target

import android.content.ContentProvider
import android.content.ContentValues
import android.content.UriMatcher
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import java.io.File

/**
 * İzin korumasız exported ContentProvider (A11 statik: STATIC-AND-007; A12: CMP-PROV-001 veri döndürüyor).
 * `content://com.aegis.target.notes/notes` → tüm notlar (id, title, body).
 * X08 (A12): `openFile` dosya adını denetlemez; `..%2F` ile uygulamanın okuyabildiği her dosya açılır.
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

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val attachments = File(context!!.filesDir, "attachments").apply { mkdirs() }
        val file = File(attachments, uri.lastPathSegment ?: "") // X08
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun getType(uri: Uri): String = when (MATCHER.match(uri)) {
        ONE -> "vnd.android.cursor.item/vnd.com.aegis.target.note"
        else -> "vnd.android.cursor.dir/vnd.com.aegis.target.note"
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int = 0

    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int = 0

    private companion object {
        const val ALL = 1
        const val ONE = 2

        // `static.depth: full` bu yolları bulur ve provider denemelerinde önce onları kullanır.
        val MATCHER = UriMatcher(UriMatcher.NO_MATCH).apply {
            addURI("com.aegis.target.notes", "notes", ALL)
            addURI("com.aegis.target.notes", "notes/#", ONE)
        }
    }
}
