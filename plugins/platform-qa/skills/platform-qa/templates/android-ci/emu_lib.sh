#!/usr/bin/env bash
# Helpers for driving an Android emulator from a script. Source this, then write steps with them:
#   settle                     wait for a cold emulator to calm down
#   install APK [APK...]       install, granting runtime permissions
#   launch | go URL            open the app from its icon | open a deep link in it
#   expect "what" "text"       pass once the text is on screen (about 50 s), else stop
#   refuse "what" "text"       pass if the text is NOT on screen now, else stop
#   tap "text"                 tap the element whose whole text or description is this
#   shot NAME                  save shots/NAME.png
#   finish                     fail if the app crashed, otherwise report success
# Needs PKG set to the app's package name.
set -uo pipefail
: "${PKG:?set PKG to the app package name}"
TRIES=${TRIES:-25}
mkdir -p shots

shot() { adb exec-out screencap -p > "shots/$1.png"; }
screen() { adb shell "uiautomator dump /sdcard/ui.xml > /dev/null 2>&1; cat /sdcard/ui.xml"; }

fail() {
  echo "FAILED: $1"; shot failed
  echo "--- on screen:"; screen | grep -oE '(text|content-desc)="[^"]+"' | sort -u | head -40
  echo "--- log:"; adb logcat -d | grep -E "FATAL EXCEPTION|E AndroidRuntime|ReactNativeJS|flutter|ANR in|$PKG.*(died|killed)" | tail -40
  exit 1
}

# Where an element is, as "x y". Compares whole labels, ignoring case.
locate() {
  screen | python3 -c '
import html, re, sys
want = sys.argv[1].lower()
for tag in re.findall(r"<node [^>]*>", sys.stdin.read()):
    labels = [html.unescape(v).lower() for v in re.findall(r" (?:text|content-desc)=\"([^\"]*)\"", tag)]
    box = re.search(r"bounds=\"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", tag)
    if want in labels and box:
        x1, y1, x2, y2 = map(int, box.groups())
        print((x1 + x2) // 2, (y1 + y2) // 2)
        break
' "$1"
}

on_screen() { screen | python3 -c 'import html, sys; sys.exit(sys.argv[1].lower() not in html.unescape(sys.stdin.read()).lower())' "$1"; }

expect() {
  for _ in $(seq 1 "$TRIES"); do if on_screen "$2"; then echo "ok: $1"; return; fi; sleep 2; done
  fail "$1 (looked for '$2')"
}
refuse() { if on_screen "$2"; then fail "$1 (found '$2')"; else echo "ok: $1"; fi; }

tap() {
  local xy
  for _ in $(seq 1 "$TRIES"); do
    xy=$(locate "$1")
    # shellcheck disable=SC2086
    if [ -n "$xy" ]; then adb shell input tap $xy; echo "tapped: $1"; sleep 2; return; fi
    sleep 2
  done
  fail "could not find '$1' to tap"
}
tap_if_shown() { if [ -n "$(locate "$1")" ]; then tap "$1"; fi; }

settle() {
  # Hide only the system's own "isn't responding" dialogs; finish still catches an app crash.
  adb shell settings put global hide_error_dialogs 1
  for _ in $(seq 1 30); do
    tap_if_shown "Wait"
    [ "$(adb shell 'cut -d. -f1 /proc/loadavg' | tr -d '\r')" -lt 4 ] && break
    sleep 4
  done
  adb logcat -c
}

install() { for apk in "$@"; do adb install -r -g "$apk" || fail "installing $apk"; done; }
launch() { adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 > /dev/null 2>&1; sleep 3; }
go() { adb shell "am start -W -a android.intent.action.VIEW -d '$1' $PKG" > /dev/null; sleep 3; }

# Turns on notification access for a listener service and checks that Android really connected it.
allow_listener() {
  adb shell cmd notification allow_listener "$PKG/$1"
  for _ in $(seq 1 10); do
    if adb shell dumpsys notification | sed -n '/Live notification listeners/,/^ *$/p' | grep -q "$1"; then echo "ok: listener connected"; return; fi
    sleep 2
  done
  fail "Android did not connect the notification listener $1"
}

# Posts a chat notification from the stand-in app: notify PACKAGE CHAT "id:text;id:text".
# The same id keeps the same time, so a repeat with a message left out looks like a deletion.
BASE=${BASE:-$(( ($(date +%s) - 600) * 1000 ))}
notify() { adb shell "am start -n $1/com.example.standin.Send --es base $BASE --es chat '$2' --es messages '$3'" > /dev/null; sleep 3; }

finish() {
  if adb logcat -d | grep -A6 "FATAL EXCEPTION" | grep -q "$PKG"; then fail "the app crashed"; fi
  echo "EMULATOR TEST PASSED"
}
