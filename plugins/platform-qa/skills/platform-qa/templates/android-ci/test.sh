#!/usr/bin/env bash
# The app's own checks. Replace the example steps: cover each thing the app exists to do,
# and at least one thing it must not do. Usage: test.sh APP.apk [STAND-IN.apk]
PKG=com.example.app
source "$(dirname "$0")/emu_lib.sh"

settle
install "$@"
launch
expect "app opens" "Welcome"
shot 1-open

# If the app depends on another app's notifications, imitate them with the stand-in:
#   allow_listener com.example.app.MyListenerService
#   notify com.other.app Tendai "1:hello;2:secret;3:bye"
#   notify com.other.app Tendai "1:hello;3:bye"
#   expect "removed message is kept" "secret"

finish
