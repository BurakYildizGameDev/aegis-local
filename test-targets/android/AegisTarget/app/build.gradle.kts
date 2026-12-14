plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "com.aegis.target"
    // compileSdk yalnızca derleme zamanı API'lerini belirler (çalışma davranışı targetSdk'dedir).
    // Compose BOM 2026.12.00 kütüphaneleri 37.1+ şart koşuyor (checkDebugAarMetadata), bu yüzden 37.2.
    compileSdk {
        version = release(37) {
            minorApiLevel = 2
        }
    }

    defaultConfig {
        applicationId = "com.aegis.target"
        minSdk = 26
        // Bilinçli olarak 34: birincil test imajı API 34 (TDD-2 §3.2, §15). Play'in güncel
        // zorunlu seviyesi 36'dır; AegisTarget mağazaya gitmeyen bir test hedefidir.
        targetSdk = 34
        versionCode = 10
        versionName = "0.0.10"

        // A10 `aegis diff` kabulü: -PaegisFixT01=true → T01 düzeltilmiş sürüm (uzun başlık kesilir).
        val fixT01 = providers.gradleProperty("aegisFixT01").map { it.toBoolean() }.getOrElse(false)
        buildConfigField("boolean", "FIX_T01", fixT01.toString())
        buildConfigField("boolean", "DIRECT_BACKEND", "false")
        if (fixT01) {
            versionNameSuffix = "-fixT01"
        }

        // T04 (native abort) için JNI kütüphanesi; derleme süresi için yalnızca emülatör/cihaz ABI'leri.
        ndk {
            abiFilters += listOf("x86_64", "arm64-v8a")
        }
        externalNativeBuild {
            cmake {
                cppFlags += ""
            }
        }
    }

    ndkVersion = "28.2.13676358"

    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
            version = "3.22.1"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Yalnızca emülatörde kurulabilsin diye: A13 kabulü release build'i de dener.
            signingConfig = signingConfigs.getByName("debug")
        }
        // A13.4 WireGuard kabulü: debug ile aynı, ama sistem proxy ayarını yok sayar ve backend'e 10.0.2.2 ile gider.
        create("direct") {
            initWith(getByName("debug"))
            matchingFallbacks += "debug"
            versionNameSuffix = "-direct"
            buildConfigField("boolean", "DIRECT_BACKEND", "true")
        }
    }

    // Proxy CA'sı makineye özeldir (`aegis cert export`, A13). Varsa debug build'e gömülür; yoksa proje yine
    // derlenir, yalnızca HTTPS yakalanamaz.
    if (file("src/debugCa/res/raw/aegis_debug_ca.pem").exists()) {
        sourceSets.getByName("debug").res.directories.add("src/debugCa/res")
        sourceSets.getByName("direct").res.directories.add("src/debugCa/res")
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    lint {
        // AegisTarget BİLEREK hatalı bir hedef uygulamadır (T01–T18); ileriki fazlarda eklenen
        // hatalar ve eski targetSdk lint'i kırmamalı.
        disable += "OldTargetApi"
        abortOnError = false
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.fragment.ktx)
    implementation(libs.androidx.security.crypto)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    debugImplementation(libs.androidx.compose.ui.tooling)
}
