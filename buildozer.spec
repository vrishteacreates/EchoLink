[app]

# App name and package identifier (change the domain part if you publish it).
title = EchoLink
package.name = echolink
package.domain = org.echolink

# Source code (main.py starts the Kivy app).
source.dir = .
source.include_exts = py,png,txt,ttf
source.exclude_dirs = tests, scripts, dist, build, bin, .git, .github, .pytest_cache, .freebuff, __pycache__
source.exclude_patterns = echolink.spec, README.md, PROJECT_STATUS.md

version = 1.0

# python-for-android recipes. sounddevice, soundfile, pycaw and opencv are
# desktop-only and are NOT needed on Android: the app uses android.media
# AudioRecord, Kivy SoundLoader, Kivy camera and Camera2 torch instead.
# scipy is optional (it only makes the sound decoder faster). Add ",scipy"
# to requirements if the Buildozer build accepts the scipy recipe.
requirements = python3,kivy,numpy

orientation = portrait
fullscreen = 0

# p4a master (v2026.05.09) currently fails with pip 26.3 when installing
# pure-Python modules (ImportError: capture_logging). The fix is on develop.
# See https://github.com/kivy/python-for-android/issues/3411
p4a.branch = develop
p4a.commit = 94e0dafad0c5e76a7f2ce4afd2630e41f3cb8ef9

# Runtime permissions used by the app (microphone, camera; the torch uses
# the camera permission).
android.permissions = RECORD_AUDIO,CAMERA
android.api = 36
android.minapi = 24
android.ndk_api = 24
android.ndk = 29
android.archs = arm64-v8a, armeabi-v7a
android.allow_backup = True
android.wakelock = False
icon.filename = %(source.dir)s/assets/icon.png
android.presplash_color = #03050B

p4a.bootstrap = sdl2
android.logcat_filters = *:S python:D
android.accept_sdk_license = True
