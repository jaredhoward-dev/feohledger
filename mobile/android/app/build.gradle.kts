import java.util.Properties

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Release signing (docs/decisions.md §707). One app signing key signs both the
// website APK and the Play bundle, so an install from either channel updates
// from the other. The key never enters this repo: CI reads it from the
// `mobile-release` GitHub Environment's secrets through the four
// FEOH_ANDROID_* variables below, and a local release build may read a
// gitignored `android/key.properties` (storeFile / storePassword / keyAlias /
// keyPassword). With neither, a release build is signed with the debug key, so
// `flutter build apk --release` still works on a laptop and in CI without
// secrets; such a build cannot update a real install and is never published.
val keyProperties = Properties().apply {
    val file = rootProject.file("key.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}

fun signingValue(env: String, property: String): String? =
    System.getenv(env)?.takeIf { it.isNotEmpty() }
        ?: keyProperties.getProperty(property)?.takeIf { it.isNotEmpty() }

val releaseStoreFile = signingValue("FEOH_ANDROID_KEYSTORE_PATH", "storeFile")
val releaseStorePassword = signingValue("FEOH_ANDROID_KEYSTORE_PASSWORD", "storePassword")
val releaseKeyAlias = signingValue("FEOH_ANDROID_KEY_ALIAS", "keyAlias")
val releaseKeyPassword = signingValue("FEOH_ANDROID_KEY_PASSWORD", "keyPassword")
val hasReleaseKey = listOf(
    releaseStoreFile, releaseStorePassword, releaseKeyAlias, releaseKeyPassword,
).all { it != null }

android {
    namespace = "com.feohledger.mobile"
    // Plugins (flutter_local_notifications and its AndroidX deps) require
    // compiling against API 37, above Flutter 3.50's default of 36.
    compileSdk = 37
    ndkVersion = flutter.ndkVersion

    compileOptions {
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        // Registered in the Play Console and, for website installs, under
        // Android developer verification (decisions §706, §707). Never change it:
        // a new id is a new app that no existing install updates to.
        applicationId = "com.feohledger.mobile"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        if (hasReleaseKey) {
            create("release") {
                // A relative storeFile resolves against android/, where
                // key.properties lives.
                storeFile = rootProject.file(releaseStoreFile!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.getByName(if (hasReleaseKey) "release" else "debug")
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

dependencies {
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs:2.1.4")
}

flutter {
    source = "../.."
}
