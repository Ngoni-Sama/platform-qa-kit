# Android release checks

Use this before an Android app is released, when you have its source or its finished APK/AAB, or when a feature "does nothing" on a phone although every build passed. These checks answer two questions the recorded walkthrough in android.md doesn't: is the code really in the build, and does the main feature work with nobody watching?

**A passed build proves only that the files it was given compiled.** One real app was published with its whole native module missing: an `android/` line in `.gitignore`, meant for a generated folder, also matched the module's own `android/` folder. CI never received it, the app fell back to "not available on this device", and every build was green. Screenshots came from a browser preview with sample data, so they looked perfect.

## 1. Check what is inside the build
Takes seconds, needs only Python, changes nothing:

```
python scripts/apk_check.py app-release.apk --source path/to/repo
python scripts/apk_check.py app-release.aab --source path/to/repo
python scripts/apk_check.py --source path/to/repo        # source only, no build yet
```

It fails when:
- native source files are ignored by Git, and names the rule responsible (Expo's generated top-level `android/` and `ios/` are allowed);
- a service, activity, receiver or provider declared in the repo is missing from the build's manifest, or its code isn't in the build.

Notes:
- Check the file people will install, downloaded from where it is published, not a fresh local build. A local build still has the ignored files.
- A module with no manifest entry needs `--expect-class com.example.MyModule`. Code shrinking can rename such classes; declared components keep their names.
- Leave out test-only apps with `--ignore path/to/folder`.
- Exit code 0 passed, 1 problems, 2 could not check. Treat 2 as not tested, never as passed.

## 2. Run the main feature on an emulator, in CI
Use this when the app's purpose can be scripted. Offer it to the user: adding files to their repo, pushing and using CI minutes all need their approval (ground rules 2 and 8).

1. Copy `templates/android-ci/` to `scripts/emulator/` in the app's repo, add `scripts/apk_check.py` beside it, and move `emulator-test.yml` to `.github/workflows/`. Edit the lines marked `EDIT`.
2. Write the app's own steps in `test.sh` with the helpers from `emu_lib.sh` (`expect`, `refuse`, `tap`, `go`, `shot`, `finish`).
3. Cover each thing the app exists to do, starting from a fresh install, including granting the permissions it asks for.
4. Add at least one thing the app must **not** do (`refuse`), so a feature that marks everything can't pass.
5. If the app reacts to another app's notifications, `build-stand-in.sh <package>` builds a small sender with that package name, and `notify` posts and changes chats. Install it on test emulators only.
6. Look at the screenshots yourself before calling it a pass.

**Make the test fail once on purpose** (an older broken build, or a wrong expected text). A check that has never failed may not be checking anything.

### Problems real runs hit
- **The emulator won't start: not enough disk space.** A release build fills the runner's disk. Build in one job and test in another, as the template does.
- **"System UI isn't responding" covers the app.** A cold emulator is overloaded. Give it 4 cores and 4 GB, and call `settle` first.
- **The APK won't install or the app dies at once.** Phone-only builds leave out x86_64 code. Build the test APK with it (React Native: `-PreactNativeArchitectures=x86_64`).
- **A message that shows for 2-3 seconds is missed**, because reading the screen takes about as long. Check the lasting result instead.
- **Publishing from CI fails with 403** when the commit changes workflow files. The built files are usually still attached to the run.
- **Every retry costs a full build.** Pass the earlier run's ID as `app_run` to reuse its APK.

## 3. Say what is still untested
An emulator with a stand-in doesn't prove the real thing. In the report, list separately what passed on the emulator, what passed on a real phone with the real other app, and what nobody has tried. Don't call a build ready for release while its main feature is in the last group. Things only a phone shows: the maker's battery limits, "Restricted setting" on apps installed from a file, and how the other app really words its notifications.

## Findings to report
- A fallback that hides a missing part ("not available on this device") with no error is a finding: suggest failing the build, and showing a clear error in the app.
- A release pipeline that never opens or runs the finished file is a finding: suggest both checks above.
