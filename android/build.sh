#!/bin/sh
# Сборка APK без Gradle (Ubuntu: apt install aapt apksigner zipalign dalvik-exchange
# android-sdk-platform-23 default-jdk). Ключ подписи jarvis.keystore: тот же ключ нужен для обновлений.
set -e
cd "$(dirname "$0")"
# Пароль ключа подписи: из окружения или из android/.env (в git не попадает).
if [ -z "$KEYSTORE_PASSWORD" ] && [ -f .env ]; then
    KEYSTORE_PASSWORD=$(sed -n 's/^KEYSTORE_PASSWORD=//p' .env | tr -d '\r')
fi
[ -n "$KEYSTORE_PASSWORD" ] || { echo "Задайте KEYSTORE_PASSWORD в android/.env (см. .env.example)" >&2; exit 1; }
export KEYSTORE_PASSWORD
JAR=/usr/lib/android-sdk/platforms/android-23/android.jar
OUT=$(mktemp -d)
mkdir "$OUT/classes"
javac -nowarn --release 8 -classpath "$JAR" -d "$OUT/classes" -encoding UTF-8 src/app/jarvis/remote/*.java
dalvik-exchange --dex --min-sdk-version=26 --output="$OUT/classes.dex" "$OUT/classes"
aapt package -f -M AndroidManifest.xml -S res -A assets -I "$JAR" -F "$OUT/unsigned.apk"
(cd "$OUT" && aapt add unsigned.apk classes.dex >/dev/null)
zipalign -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
[ -f jarvis.keystore ] || keytool -genkeypair -keystore jarvis.keystore \
    -storepass:env KEYSTORE_PASSWORD -keypass:env KEYSTORE_PASSWORD \
    -alias jarvis -keyalg RSA -keysize 2048 -validity 10000 -dname CN=Jarvis
apksigner sign --ks jarvis.keystore --ks-pass env:KEYSTORE_PASSWORD --out jarvis.apk "$OUT/aligned.apk"
rm -rf "$OUT" jarvis.apk.idsig
