#!/bin/sh
# Тесты приложения без телефона и без ключа подписи (Ubuntu, пакеты — как в build.sh):
#   wsl -d Ubuntu -- sh android/test/run.sh [папка для снимков экранов]
# Экраны проверяются, если скачаны библиотеки (см. pom.xml) в ~/jarvis-test/lib или $JARVIS_TEST_LIB.
set -e
SHOTS=${1:-}
[ -z "$SHOTS" ] || SHOTS=$(mkdir -p "$SHOTS" && cd "$SHOTS" && pwd)
cd "$(dirname "$0")/.."
JAR=/usr/lib/android-sdk/platforms/android-23/android.jar
LIB=${JARVIS_TEST_LIB:-$HOME/jarvis-test/lib}
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
mkdir "$OUT/classes" "$OUT/plain" "$OUT/screens"
echo "Сборка без подписи"
javac -nowarn -Xlint:-options --release 8 -classpath "$JAR" -d "$OUT/classes" -encoding UTF-8 src/app/jarvis/remote/*.java
dalvik-exchange --dex --min-sdk-version=26 --output="$OUT/classes.dex" "$OUT/classes"
aapt package -f -M AndroidManifest.xml -S res -A assets -I "$JAR" -F "$OUT/app.apk"
echo "Проверки без Android"
javac -nowarn -classpath "$OUT/classes:$JAR" -d "$OUT/plain" -encoding UTF-8 test/VadTest.java test/DesignTest.java test/LiveTest.java test/ControlTest.java
java -cp "$OUT/plain:$OUT/classes:$JAR" app.jarvis.remote.VadTest
java -cp "$OUT/plain:$OUT/classes:$JAR" app.jarvis.remote.DesignTest
java -cp "$OUT/plain:$OUT/classes:$JAR" app.jarvis.remote.LiveTest
java -cp "$OUT/plain:$OUT/classes:$JAR" app.jarvis.remote.ControlTest
if [ ! -d "$LIB" ]; then
    echo "Экраны НЕ проверены: нет библиотек в $LIB (см. test/pom.xml)"
    exit 0
fi
echo "Проверки экранов"
mkdir -p "$OUT/screens/com/android/tools"
cat > "$OUT/screens/com/android/tools/test_config.properties" <<CONFIG
android_merged_manifest=$PWD/AndroidManifest.xml
android_merged_assets=$PWD/assets
android_resource_apk=$OUT/app.apk
android_custom_package=app.jarvis.remote
CONFIG
javac -nowarn -classpath "$OUT/classes:$LIB/*" -d "$OUT/screens" -encoding UTF-8 test/ScreenTest.java
java -Drobolectric.offline=true -Drobolectric.dependency.dir="$LIB" -Dshots="$SHOTS" -Dfile.encoding=UTF-8 -Dstdout.encoding=UTF-8 --enable-native-access=ALL-UNNAMED \
    --add-opens java.base/java.io=ALL-UNNAMED \
    -cp "$OUT/screens:$OUT/classes:$LIB/*" org.junit.runner.JUnitCore app.jarvis.remote.ScreenTest
