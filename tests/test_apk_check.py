"""Tests for apk_check.py, on small made-up builds. Usage: python -m unittest discover tests"""
import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "plugins/platform-qa/skills/platform-qa/scripts"))
import apk_check  # noqa: E402

SERVICE = "com.example.sync.SyncService"
MANIFEST = """<manifest xmlns:android="http://schemas.android.com/apk/res/android" xmlns:tools="http://schemas.android.com/tools">
  <application>
    <service android:name=".SyncService" />
    <provider android:name="com.other.Gone" tools:node="remove" />
  </application></manifest>"""


def dex(defined, referenced=()):
    """A minimal .dex: 'referenced' classes have a name in the file but no definition."""
    names = [f"L{n.replace('.', '/')};".encode() for n in (*defined, *referenced)]
    strings_at = 0x70
    types_at = strings_at + 4 * len(names)
    classes_at = types_at + 4 * len(names)
    data_at = classes_at + 32 * len(defined)
    offsets, data = [], b""
    for n in names:
        offsets.append(data_at + len(data))
        data += bytes([len(n)]) + n + b"\0"
    head = bytearray(0x70)
    struct.pack_into("<II", head, 0x38, len(names), strings_at)
    struct.pack_into("<II", head, 0x40, len(names), types_at)
    struct.pack_into("<II", head, 0x60, len(defined), classes_at)
    return (bytes(head) + b"".join(struct.pack("<I", o) for o in offsets)
            + b"".join(struct.pack("<I", i) for i in range(len(names)))
            + b"".join(struct.pack("<I", i) + bytes(28) for i in range(len(defined))) + data)


class ApkCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        module = self.repo / "modules/sync/android"
        self.write(module / "build.gradle", 'android {\n  namespace "com.example.sync"\n}\n')
        self.write(module / "src/main/AndroidManifest.xml", MANIFEST)
        self.write(module / "src/main/java/SyncService.kt", "class SyncService")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def apk(self, defined, referenced=(), manifest=(), encoding="utf-16le", bundle=False):
        path = self.tmp / ("app.aab" if bundle else "app.apk")
        prefix = ("base/dex/", "base/manifest/") if bundle else ("", "")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(prefix[0] + "classes.dex", dex(defined, referenced))
            z.writestr(prefix[1] + "AndroidManifest.xml", b"\0\0".join(m.encode(encoding) for m in manifest) + b"\0\0")
        return str(path)

    def check(self, *args, **kw):
        return apk_check.check(*args, **kw)[0]

    def test_complete_build_passes(self):
        good = self.apk(["com.example.Main", SERVICE], manifest=[SERVICE])
        self.assertEqual([], self.check(good, str(self.repo)))

    def test_app_bundle_passes(self):
        good = self.apk(["com.example.Main", SERVICE], manifest=[SERVICE], encoding="utf-8", bundle=True)
        self.assertEqual([], self.check(good, str(self.repo)))

    def test_missing_module_is_reported(self):
        problems = self.check(self.apk(["com.example.Main"]), str(self.repo))
        self.assertEqual(2, len(problems), problems)
        self.assertTrue(all(SERVICE in p for p in problems))

    def test_name_without_code_is_not_enough(self):
        hollow = self.apk(["com.example.Main"], referenced=[SERVICE], manifest=[SERVICE])
        self.assertIn("its code is missing", self.check(hollow, str(self.repo))[0])

    def test_longer_name_does_not_match(self):
        other = self.apk(["com.example.Main", SERVICE], manifest=[SERVICE + "Helper"])
        self.assertIn("missing from the build's manifest", self.check(other, str(self.repo))[0])

    def test_ignore_rule_that_hides_native_code(self):
        self.write(self.repo / ".gitignore", "android/\n")
        problems = self.check(source=str(self.repo))
        self.assertEqual(1, len(problems), problems)
        self.assertIn(".gitignore:1:android/", problems[0])

    def test_expo_generated_folder_may_be_ignored(self):
        self.write(self.repo / ".gitignore", "/android/\n")
        self.write(self.repo / "app.json", "{}")
        self.write(self.repo / "android/app/src/main/java/MainActivity.kt", "class MainActivity")
        self.assertEqual([], self.check(source=str(self.repo)))

    def test_test_only_folder_can_be_left_out(self):
        self.write(self.repo / "ci/fake/AndroidManifest.xml", MANIFEST.replace(".SyncService", "com.fake.Sender"))
        good = self.apk([SERVICE], manifest=[SERVICE])
        self.assertEqual(2, len(self.check(good, str(self.repo))))
        self.assertEqual([], self.check(good, str(self.repo), ignore=["ci/fake"]))

    def test_expected_class(self):
        build = self.apk([SERVICE])
        self.assertEqual([], self.check(build, expect=[SERVICE]))
        self.assertEqual(1, len(self.check(build, expect=["com.example.Missing"])))

    def test_exit_codes(self):
        broken = self.tmp / "broken.apk"
        broken.write_bytes(b"not a zip")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, apk_check.main([self.apk([SERVICE]), "--expect-class", SERVICE]))
            self.assertEqual(1, apk_check.main([self.apk(["a.B"]), "--expect-class", SERVICE]))
            self.assertEqual(2, apk_check.main([str(broken)]))
            self.assertEqual(2, apk_check.main(["--source", str(self.tmp / "nowhere")]))


if __name__ == "__main__":
    unittest.main()
