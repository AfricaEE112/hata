import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Номер збірки з GitHub Actions: кожна нова APK ставиться поверх старої
val build = (System.getenv("ORGANISM_BUILD") ?: System.getenv("GITHUB_RUN_NUMBER") ?: "1").toInt()

android {
    namespace = "app.organism"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.organism"
        minSdk = 28 // Health Connect працює з Android 9
        targetSdk = 35
        versionCode = build
        versionName = "0.1.$build"
    }

    signingConfigs {
        // Ключ лежить у репозиторії, щоб будь-яка збірка оновлювала вже встановлену апку.
        create("organism") {
            storeFile = file("organism.jks")
            storePassword = "organism-android"
            keyAlias = "organism"
            keyPassword = "organism-android"
        }
    }

    buildTypes {
        release {
            // R8 викидає з Compose, Health Connect і WorkManager усе, чого апка не кличе: ~8 МБ → ~2 МБ
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName("organism")
        }
        debug {
            signingConfig = signingConfigs.getByName("organism")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
    lint {
        checkReleaseBuilds = false
        abortOnError = false
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.work:work-runtime-ktx:2.10.0")
}
