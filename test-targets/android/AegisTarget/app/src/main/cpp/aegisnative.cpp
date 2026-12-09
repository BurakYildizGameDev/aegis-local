#include <jni.h>
#include <android/log.h>
#include <cstdlib>
#include <cstring>

// BİLEREK HATALI (T04): "boom" girdisi süreci abort() ile öldürür.
extern "C" JNIEXPORT jint JNICALL
Java_com_aegis_target_NativeLib_check(JNIEnv *env, jclass, jstring input) {
    const char *text = env->GetStringUTFChars(input, nullptr);
    const bool boom = std::strcmp(text, "boom") == 0;
    const jint length = static_cast<jint>(std::strlen(text));
    env->ReleaseStringUTFChars(input, text);
    if (boom) {
        __android_log_print(ANDROID_LOG_ERROR, "aegisnative", "boom: aborting");
        std::abort();
    }
    return length;
}
