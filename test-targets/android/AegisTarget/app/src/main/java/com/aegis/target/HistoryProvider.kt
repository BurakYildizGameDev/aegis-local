package com.aegis.target

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.net.Uri

/**
 * X07 (A12): izin korumasız exported provider; çağıranın `projection` değerini denetlemeden SQL'e koyar.
 * Tablo boştur (normal sorgu veri döndürmez) ama `* FROM sqlite_master --` bütün şemayı döndürür.
 */
class HistoryProvider : ContentProvider() {
    private lateinit var helper: SQLiteOpenHelper

    override fun onCreate(): Boolean {
        helper = object : SQLiteOpenHelper(context as Context, "history.db", null, 1) {
            override fun onCreate(db: SQLiteDatabase) {
                db.execSQL("CREATE TABLE history (_id INTEGER PRIMARY KEY, note_id INTEGER, opened_at INTEGER)")
            }

            override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit
        }
        return true
    }

    override fun query(
        uri: Uri,
        projection: Array<out String>?,
        selection: String?,
        selectionArgs: Array<out String>?,
        sortOrder: String?,
    ): Cursor = helper.readableDatabase
        .query("history", projection, selection, selectionArgs, null, null, sortOrder) // X07

    override fun getType(uri: Uri): String = "vnd.android.cursor.dir/vnd.com.aegis.target.history"

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int = 0

    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int = 0
}
