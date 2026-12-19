# Platform QA kit for Claude

Have Claude test a live web platform end to end and hand you a **walkthrough report**: every page and AI agent checked, a short video per section, ranked findings and concrete **suggested fixes**.

- **Read-only.** Claude looks around and won't change, send, buy or delete anything unless you approve that exact action. Test prompts to AI agents are marked `[QA TEST]`.
- **You sign in yourself.** Claude never types your password.
- **Videos show only the browser.** They're built from screenshots (or GIF recordings) of the browser tab, so your other apps, chats and Claude sessions never appear in them.

## What you get
`Videos/qa-<site>/` (or your Cowork folder) containing:
- `report.html`: a clean Apple-font, neumorphic report (light and dark) with section tiles, a Now / Next / Later fix plan, and per section the steps with PASS / FAIL, the click-to-play video, the findings, a **Suggested fixes** panel (effort, owner, how) and diagrams where useful.
- `videos/`: one web-ready MP4 per section plus poster images.
- `index.html`: opens the report, so you can upload the folder as-is to any static host (Vercel, Netlify, Cloudflare Pages, GitHub Pages).

## Install — pick one

### 1. Claude app: chat, Cowork, and Claude Code (signed in)
1. Download **[`dist/platform-qa.zip`](dist/platform-qa.zip)** from this repo.
2. In the Claude app, go to **Settings → Capabilities** and turn on **Code execution and file creation**.
3. Go to **Customize → Skills**, click **+ → Create skill → Upload a skill**, and choose the ZIP.

The skill then shows up in chat and Cowork; type `/` to pick it. Claude Code also loads it automatically when you're signed in with the same Claude account (Claude Code v2.1.273 or newer; check with `/skills`).
On Team or Enterprise, an owner may need to allow user-created skills.

### 2. Claude Code plugin
In Claude Code:
```
/plugin marketplace add Ngoni-Sama/platform-qa-kit
/plugin install platform-qa@platform-qa-kit
```
Update later with `/plugin marketplace update platform-qa-kit`.

### 3. Manual copy (Claude Code)
```
git clone https://github.com/Ngoni-Sama/platform-qa-kit.git
```
Copy `plugins/platform-qa/skills/platform-qa` to `~/.claude/skills/platform-qa` (Windows: `%USERPROFILE%\.claude\skills\platform-qa`).

## Which browser it uses
| Where you run it | Browser Claude drives | Videos |
|---|---|---|
| **Claude desktop app → Code tab** | The built-in browser panel (separate sign-ins; show it with Ctrl+Shift+B / ⌘⇧B) | MP4s from screenshots |
| **Cowork**, **Claude in Chrome**, Claude Code with Chrome | Your real Chrome via the Claude in Chrome extension (uses your Chrome sign-ins; works in a new tab) | GIF recordings, converted to MP4 when Python is available |

If neither browser is available, Claude asks you to enable Claude in Chrome.

## Android apps (APK)
Open the app in an emulator (BlueStacks, LDPlayer, Nox, Android Studio) or plug in a phone with USB debugging on, then ask: "QA the app open in BlueStacks". Claude drives it over **adb**: it reads each screen's UI tree, taps, takes numbered screenshots, records the device screen per section (`adb screenrecord`, so only the app appears) and reads the device log. It also checks things web runs can't, like whether exports and downloads opened in Chrome work without a login, booking/payment amounts, back-button loops and cold-start time.

- Needs `adb`: BlueStacks ships it (`C:\Program Files\BlueStacks_nxt\HD-Adb.exe`; turn on *Settings → Advanced → Android Debug Bridge*), or install Android platform-tools.
- Windows helper: `scripts/adb_qa.ps1` (`init`, `ui`, `shot`, `tap`, `recstart`/`recstop`, `logerr`, …). On macOS/Linux Claude uses the same `adb` commands directly.
- You still sign in yourself on the emulator. See [`references/android.md`](plugins/platform-qa/skills/platform-qa/references/android.md).

### Before you release an Android app
Ask: "check this build before release". Two checks, described in [`references/android-release.md`](plugins/platform-qa/skills/platform-qa/references/android-release.md):

- **What's in the build:** `python scripts/apk_check.py app-release.apk --source <repo>` fails if native code is ignored by Git, or if a service or screen declared in the source isn't in the APK or AAB. Takes seconds, needs only Python, and also works as a CI step.
- **Does it work:** [`templates/android-ci/`](plugins/platform-qa/skills/platform-qa/templates/android-ci) is a GitHub Actions emulator test to copy into your app. It installs the app, taps through it, checks what's on screen and keeps screenshots. A small stand-in app can imitate another app's notifications.

## Requirements for videos
- **Python 3** and **ffmpeg**: `winget install Gyan.FFmpeg` (Windows), `brew install ffmpeg` (Mac), `apt install ffmpeg` (Linux), or just `pip install imageio-ffmpeg`.
- Without a shell (for example the Chrome extension on its own), Claude puts screenshots or GIFs straight into the report instead.

## Run a test
1. Type `/platform-qa https://your-platform.example.com`, or just ask: "test and record my platform at …".
2. Sign in when Claude asks, using email and password (SSO buttons often pick the wrong account), and tick **Remember me**.
3. Approve the test plan. Claude lists read-only checks separately from tests that send prompts to AI agents, since those use credits.
4. Let it run. You can keep using your computer.

## Sharing results
Reports usually show real people's data (staff emails, customer names), so keep them private. The skill checks a GitHub repo is private before pushing, asks which git identity to use, and warns that free web hosting such as Vercel is public. See [`references/publishing.md`](plugins/platform-qa/skills/platform-qa/references/publishing.md).

## For maintainers
- Skill source: `plugins/platform-qa/skills/platform-qa/`. Read `SKILL.md` first; `references/pitfalls.md` lists every problem real runs hit and its fix.
- Run the tests with `python -m unittest discover tests`.
- After editing, rebuild the upload ZIP with `python build_zip.py` and commit `dist/platform-qa.zip`.
- Check the manifests with `claude plugin validate .` (repo root) and `claude plugin validate plugins/platform-qa`.
