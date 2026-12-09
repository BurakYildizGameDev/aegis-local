plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "com.aegis.target"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.aegis.target"
        minSdk = 26
        // Bilinçli olarak 34: birincil test imajı API 34 (TDD-2 §3.2, §15). Play'in güncel
        // zorunlu seviyesi 36'dır; AegisTarget mağazaya gitmeyen bir test hedefidir.
        targetSdk = 34
        versionCode = 1
        versionName = "0.0.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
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
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    debugImplementation(libs.androidx.compose.ui.tooling)
}
