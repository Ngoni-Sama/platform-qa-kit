#!/usr/bin/env bash
# Builds the stand-in app without Gradle: build-stand-in.sh PACKAGE OUTPUT.apk
# Use the package name your app listens for. Install the result on test emulators only.
set -euo pipefail
PACKAGE=$1
OUTPUT=$(realpath -m "$2")
TOOLS=$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)
JAR=$(ls -d "$ANDROID_HOME"/platforms/android-[0-9]*/android.jar | sort -V | tail -1)
WORK=$(mktemp -d)
cd "$(dirname "$0")/stand-in"
sed "s/STANDIN_PACKAGE/$PACKAGE/" AndroidManifest.xml > "$WORK/AndroidManifest.xml"
javac -source 8 -target 8 -nowarn -classpath "$JAR" -d "$WORK" Send.java
"$TOOLS/d8" --min-api 28 --lib "$JAR" --output "$WORK" "$WORK/com/example/standin/Send.class"
"$TOOLS/aapt2" link -I "$JAR" --manifest "$WORK/AndroidManifest.xml" -o "$WORK/raw.apk"
(cd "$WORK" && zip -q raw.apk classes.dex)
"$TOOLS/zipalign" -f 4 "$WORK/raw.apk" "$WORK/aligned.apk"
keytool -genkeypair -keystore "$WORK/test.jks" -storepass testtest -keypass testtest -alias test -keyalg RSA -dname CN=test 2> /dev/null
"$TOOLS/apksigner" sign --ks "$WORK/test.jks" --ks-pass pass:testtest --out "$OUTPUT" "$WORK/aligned.apk"
echo "built $OUTPUT as $PACKAGE"
