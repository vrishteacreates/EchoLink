#!/usr/bin/env bash
# Build the EchoLink APK.
# Buildozer needs Linux (Ubuntu) or WSL2. It does not run on native Windows.
# Run from the project folder inside Linux / WSL:
#   bash scripts/build_apk.sh
# Result: bin/echolink-1.0-*.apk
#
# First build: install Buildozer, then let it download the Android SDK, NDK
# and python-for-android (several GB; needs Internet during the BUILD only,
# not when the app runs).
set -e
cd "$(dirname "$0")/.."

python3 -m pip install --user buildozer cython==0.29.36
buildozer android debug
ls -lh bin/*.apk
