# Android apps (APK on an emulator or device)

Use this when the thing under test is an Android app (an APK in BlueStacks, LDPlayer, Nox, an Android Studio emulator, or a phone on USB) instead of a website. You drive it over **adb**; the browser tools are not used. Ground rules 1–8 in SKILL.md still apply. For checking a build before release, or running the main feature automatically in CI, see **android-release.md**.

## Tools
- `scripts/adb_qa.ps1` (Windows) wraps everything below and checks the foreground app after every tap or key press. On macOS/Linux use the raw `adb` commands in the table.
- **adb:** on PATH, or bundled with the emulator: BlueStacks `C:\Program Files\BlueStacks_nxt\HD-Adb.exe` (turn on *Settings → Advanced → Android Debug Bridge*), LDPlayer `adb.exe` in its install folder, Nox `nox_adb.exe`, Android SDK `platform-tools\adb.exe`.
- ffmpeg (for `make_videos.py`), as for web runs.

| Step | adb_qa.ps1 | Raw adb |
|---|---|---|
| Find device | `init -Out <qa> -Package <id>` | `adb devices` (BlueStacks shows `emulator-5554` or `127.0.0.1:5555`) |
| Find the app | `packages`, then `top` | `adb shell pm list packages -3`; `adb shell dumpsys activity activities \| grep mResumedActivity` |
| App facts | `info` | `adb shell dumpsys package <id> \| grep -E 'versionName\|targetSdk\|granted=true'` |
| Read the screen | `ui <name>` | `adb shell uiautomator dump /sdcard/u.xml && adb pull /sdcard/u.xml` |
| Find a control | `find "Sign up"` | read `bounds="[x1,y1][x2,y2]"` from the XML, tap the centre |
| Screenshot | `shot <name>` | `adb exec-out screencap -p > shot.png` |
| Act | `tap 450,671` · `text "[QA TEST] hi"` · `key 4` · `swipe "450 1300 450 400 400"` | `adb shell input tap/text/keyevent/swipe …` |
| Logs | `logclear`, then `logerr` | `adb logcat -c`; `adb logcat -d *:W` |
| Video | `recstart 04-booking` … `recstop 04-booking` | `adb shell screenrecord --time-limit 170 /sdcard/v.mp4`, stop with `pkill -INT screenrecord`, `adb pull` |

## Workflow
1. **Set up.** With the source or APK at hand, run `apk_check.py` first (see android-release.md). Then `init`, confirm the app is in the foreground (`top`), record version, targetSdk, Android version, screen size and timezone (`info`). Note granted permissions — camera, microphone or overlay with no feature that needs them is a finding.
2. **Signed-out pass first.** Walk every tab and menu item as a guest: `ui` + `shot` on each screen. Check what a guest can see that they shouldn't (exports, member lists, message links).
3. **Ask the user to sign in on the emulator themselves**, then confirm by reading the dashboard with `ui`.
4. **Plan (A) read-only and (B) actions** as for web runs. Typical B items for apps: booking, sending a message, export/download, starting a payment and stopping at the payment page.
5. **One recording per section** (`recstart`/`recstop`), a numbered screenshot at every step (`01-…`, `02-…` — users often paste these into a document later), `ui` after every navigation.
6. **Checks specific to apps:**
   - **Downloads and web links that open in Chrome:** read the URL (`adb shell dumpsys activity activities | grep -oE 'https?://[^ }]+'`) and request it from the PC **without** cookies (`curl -s -o NUL -w "%{http_code} %{content_type} %{size_download}"`). A 200 with the real file means it is public. Test only the one ID you were shown; never enumerate other IDs.
   - **Counts across screens:** list item vs detail page vs picker vs export (e.g. "20 slots" on the card, 24 in the picker, 957 rows in the export).
   - **Dates and times:** past items still bookable, missing dates, odd minutes (`:59`) that point at timestamp bugs; compare with the device timezone from `info`.
   - **Refresh:** after an action, check every screen that shows the same number; note which ones need pull-to-refresh.
   - **Payments:** compare the amount and currency the app sends with what the payment page shows, and the merchant name. Stop before entering any details.
   - **Back stack:** press the app's own back arrow (`tap 34,69` style) and Android Back (`key 4`) on each flow; report screens that loop, skip or lose drafts.
   - **Accessibility:** `ui` prints `(NO LABEL)` for clickable controls without text or description, and links that are not exposed as clickable.
   - **Startup:** `adb shell am force-stop <id>` then `adb shell am start -W -n <id>/<activity>` gives TotalTime (cold start) and shows whether the session survives. Read `logerr` right after: push-token, Firebase and network errors show up here.
7. **Videos:** list each recording in the manifest as `{"id": "booking", "video": "<qa>/videos/04-booking.mp4"}` (or build slides from the step screenshots) and run `make_videos.py build`.
8. **Report** as usual (references/report-guide.md). In the header give package, version, device/emulator, Android version and backend host instead of a URL.

## Rules that matter more on a device
- **One action per call, then read the screen.** Never chain several taps blindly: one mistap can leave the app, and later taps land in another app or the Play Store. `adb_qa.ps1` warns when the foreground app changes — stop and recover (`launch`) before continuing.
- **Coordinates come from the latest `ui` dump**, not from a previous screen. Menus shift when signed in (extra profile header).
- **Android Back with no on-screen keyboard leaves the screen** (emulators use the PC keyboard, so there is no keyboard to close) and can discard what you typed. Don't press Back to "close the keyboard".
- **Recordings stop at 180 s** (Android limit; the script caps at 170 s). Keep each section short, check the pulled file's length (`ffmpeg -i`), and split long sections.
- **Recordings show only the device screen**, so they are safe to share — but they do show the signed-in account's name and email and other people's names.
- **Emulator overlays:** "Pointer location" or "Show taps" developer options draw over every screenshot. Mention it, or ask the user to switch them off before recording.
- **Logcat is noisy.** Filter to the app's PID and known prefixes (`ReactNativeJS`, `AndroidRuntime`, `FATAL`, `okhttp`, `Flutter`, `chromium`); ignore emulator GL warnings.
