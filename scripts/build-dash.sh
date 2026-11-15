#!/usr/bin/env bash
# Build src/ryuoctl/assets/ryuoctl-dash.jar (the on-cooler dashboard renderer)
# from android/RyuoDash.java.
#
# Needs a JDK (17+), Android's d8 (from the r8 jar on Google's Maven) and the
# API 33 android.jar. Defaults point at ~/.local/opt; override with
#   JAVA_HOME=...  R8_JAR=...  ANDROID_JAR=...
set -euo pipefail
cd "$(dirname "$0")/.."
OPT="$HOME/.local/opt"
JAVA_HOME="${JAVA_HOME:-$OPT/jdk21}"  # setup-java sets JAVA_HOME in CI
R8_JAR="${R8_JAR:-$OPT/android-build/r8.jar}"
ANDROID_JAR="${ANDROID_JAR:-$OPT/android-build/android.jar}"
for f in "$JAVA_HOME/bin/javac" "$R8_JAR" "$ANDROID_JAR"; do
  [ -e "$f" ] || { echo "missing $f (see the header of $0)" >&2; exit 1; }
done
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"$JAVA_HOME/bin/javac" --release 11 -Xlint:-options -encoding UTF-8 \
  -cp "$ANDROID_JAR" -d "$work/classes" android/RyuoDash.java
"$JAVA_HOME/bin/java" -cp "$R8_JAR" com.android.tools.r8.D8 --release --min-api 33 \
  --lib "$ANDROID_JAR" --output "$work/out.jar" "$work"/classes/*.class
install -m 0644 "$work/out.jar" src/ryuoctl/assets/ryuoctl-dash.jar
echo "built src/ryuoctl/assets/ryuoctl-dash.jar ($(du -h src/ryuoctl/assets/ryuoctl-dash.jar | cut -f1))"
