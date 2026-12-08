#!/usr/bin/env bash
# Build the Android release artifacts the way every workflow does
# (docs/decisions.md §707), so CI's unsigned proof build and the signed
# release job cannot drift apart.
#
#   mobile/scripts/build_android_release.sh apk web    # the website APK
#   mobile/scripts/build_android_release.sh aab play   # the Play bundle
#
# The distribution decides one thing in the app: only `web` carries the
# "new version" prompt (AppConfig.distribution). A Play build must not: Play
# forbids an app updating itself outside Play.
#
# Signing is the Gradle build's business (android/app/build.gradle.kts): with
# the FEOH_ANDROID_KEYSTORE_PATH / _KEYSTORE_PASSWORD / _KEY_ALIAS /
# _KEY_PASSWORD variables set it signs with the app signing key, without them
# with the debug key. This script never reads or prints any of them.
#
# After the build it refuses an artifact whose merged manifest asks for
# REQUEST_INSTALL_PACKAGES: the app never installs anything, and a plugin
# that slipped the permission in would put it in front of Play review.
set -euo pipefail

kind=${1:-}
distribution=${2:-}
case "$kind" in apk | aab) ;; *)
	echo "usage: $0 <apk|aab> <web|play>" >&2
	exit 2
	;;
esac
case "$distribution" in web | play) ;; *)
	echo "usage: $0 <apk|aab> <web|play>" >&2
	exit 2
	;;
esac

cd "$(dirname "$0")/.."

# `version: 1.2.3+4` — the build name and the versionCode. Flutter reads both
# from the pubspec itself; the app is told its own code through a define,
# since it has no other way to know it (the update prompt compares it).
version_line=$(grep -E '^version: ' pubspec.yaml)
version=${version_line#version: }
build_name=${version%%+*}
build_number=${version##*+}
if ! [[ "$build_name" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$build_number" =~ ^[0-9]+$ ]]; then
	echo "::error::pubspec.yaml version '$version' is not X.Y.Z+N" >&2
	exit 1
fi

defines=(
	"--dart-define=FEOH_DISTRIBUTION=$distribution"
	"--dart-define=FEOH_BUILD_NUMBER=$build_number"
)
# The deployed API and public-site origins (mobile/lib/config.dart). The
# release workflow passes them from the repository variables the web deploy
# uses and refuses to build without them; CI's proof build leaves them unset,
# so its APK talks to the local dev backend, which is all it is for.
if [ -n "${FEOH_API_URL:-}" ]; then
	defines+=("--dart-define=FEOH_API_URL=$FEOH_API_URL")
fi
if [ -n "${FEOH_PUBLIC_WEB_URL:-}" ]; then
	defines+=("--dart-define=FEOH_PUBLIC_WEB_URL=$FEOH_PUBLIC_WEB_URL")
fi

if [ "$kind" = apk ]; then
	flutter build apk --release "${defines[@]}"
	artifact=build/app/outputs/flutter-apk/app-release.apk
else
	flutter build appbundle --release "${defines[@]}"
	artifact=build/app/outputs/bundle/release/app-release.aab
fi
[ -f "$artifact" ] || {
	echo "::error::the build did not produce $artifact" >&2
	exit 1
}

# Every merged release manifest the build wrote. None found means the Gradle
# layout moved and this check would pass by reading nothing, so that fails.
mapfile -t manifests < <(find build/app/intermediates -name AndroidManifest.xml -path '*elease*' 2>/dev/null)
if [ ${#manifests[@]} -eq 0 ]; then
	echo "::error::no merged release AndroidManifest.xml under build/app/intermediates" >&2
	exit 1
fi
if grep -l 'android.permission.REQUEST_INSTALL_PACKAGES' "${manifests[@]}"; then
	echo "::error::the merged manifest requests REQUEST_INSTALL_PACKAGES (decisions §707)" >&2
	exit 1
fi

# The APK itself, too, when the SDK's aapt2 is on the runner.
if [ "$kind" = apk ] && [ -n "${ANDROID_HOME:-}" ]; then
	aapt2=$(find "$ANDROID_HOME/build-tools" -name aapt2 -type f 2>/dev/null | sort -V | tail -n 1)
	if [ -n "$aapt2" ] && "$aapt2" dump permissions "$artifact" | grep -q 'REQUEST_INSTALL_PACKAGES'; then
		echo "::error::$artifact requests REQUEST_INSTALL_PACKAGES (decisions §707)" >&2
		exit 1
	fi
fi

echo "Built $artifact: $build_name ($build_number), distribution $distribution"
