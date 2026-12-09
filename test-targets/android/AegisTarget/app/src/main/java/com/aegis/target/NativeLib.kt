package com.aegis.target

/** JNI köprüsü (app/src/main/cpp/aegisnative.cpp). */
object NativeLib {
    init {
        System.loadLibrary("aegisnative")
    }

    @JvmStatic
    external fun check(input: String): Int
}
