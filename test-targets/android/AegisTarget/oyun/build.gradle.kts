// Bilerek bozulan küçük bir oyun (ADR 0057, 0058, 0060). Beş sürüm: sağlam, donan, siyah kalan, kaydını
// bozan, yavaş açılan (ADR 0096).
plugins {
    alias(libs.plugins.android.application)
}

android {
    namespace = "com.aegis.oyun"
    compileSdk {
        version = release(37) {
            minorApiLevel = 2
        }
    }

    defaultConfig {
        applicationId = "com.aegis.oyun"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "0.0.1"
    }

    flavorDimensions += "hata"
    productFlavors {
        create("saglam") {
            dimension = "hata"
            buildConfigField("String", "HATA", "\"\"")
        }
        create("donan") {
            dimension = "hata"
            buildConfigField("String", "HATA", "\"donma\"")
        }
        create("siyah") {
            dimension = "hata"
            buildConfigField("String", "HATA", "\"siyah\"")
        }
        create("kayit") {
            dimension = "hata"
            buildConfigField("String", "HATA", "\"kayit\"")
        }
        create("yavas") {
            dimension = "hata"
            buildConfigField("String", "HATA", "\"yavas\"")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        buildConfig = true
    }
}

androidComponents {
    beforeVariants(selector().withBuildType("release")) { it.enable = false }
}
