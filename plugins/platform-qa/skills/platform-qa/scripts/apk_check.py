#!/usr/bin/env python3
"""Check that an Android build really contains the code its source declares.

A build can pass while shipping without its native code: an ignore rule such as
"android/" keeps a local module out of Git, CI builds without it, and the app
falls back quietly. This opens the finished APK or AAB and compares it with the
source. Read-only, Python 3.9+, no other packages.

  python apk_check.py app-release.apk --source path/to/repo
  python apk_check.py app-release.aab --expect-class com.example.SyncService
  python apk_check.py --source path/to/repo          (source checks only)

Exit code: 0 = passed, 1 = problems found, 2 = could not check.
"""
import argparse
import os
import re
import struct
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

ANDROID = "{http://schemas.android.com/apk/res/android}"
TOOLS = "{http://schemas.android.com/tools}"
SKIP_DIRS = {".git", ".gradle", ".expo", ".dart_tool", "node_modules", "build", "dist", "Pods", "DerivedData"}
NON_RELEASE = {"test", "androidTest", "debug"}
SOURCE_EXT = (".kt", ".java", ".swift", ".m", ".mm", ".c", ".cc", ".cpp", ".gradle", ".gradle.kts")
EXPO_CONFIG = ("app.json", "app.config.js", "app.config.ts")


def long_path(path):
    """Windows refuses paths over 260 characters unless they carry this prefix."""
    path = os.path.abspath(path)
    return "\\\\?\\" + path if os.name == "nt" and not path.startswith("\\\\") else path


def defined_classes(dex):
    """Names of the classes a .dex file defines, not ones it only refers to."""
    strings = struct.unpack_from("<I", dex, 0x3C)[0]
    types = struct.unpack_from("<I", dex, 0x44)[0]
    count, offset = struct.unpack_from("<II", dex, 0x60)
    out = set()
    for i in range(count):
        type_index = struct.unpack_from("<I", dex, offset + i * 32)[0]
        string_index = struct.unpack_from("<I", dex, types + type_index * 4)[0]
        at = struct.unpack_from("<I", dex, strings + string_index * 4)[0]
        while dex[at] & 0x80:  # skip the length, a variable-size number
            at += 1
        at += 1
        name = dex[at:dex.index(b"\0", at)].decode("utf-8", "replace")
        out.add(name[1:-1].replace("/", "."))
    return out


def read_build(path):
    """Returns (classes defined in the build, raw bytes of its merged manifest)."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        classes = set()
        for name in names:
            if re.search(r"(^|/)classes\d*\.dex$", name):
                classes |= defined_classes(z.read(name))
        manifests = [n for n in names if n == "AndroidManifest.xml" or n.endswith("/manifest/AndroidManifest.xml")]
        if not classes or not manifests:
            raise ValueError("no Android code or manifest inside")
        return classes, b"".join(z.read(n) for n in manifests)


def in_manifest(raw, name):
    """True if the compiled manifest (UTF-8 or UTF-16 strings) holds exactly this name."""
    for encoded, unit in ((name.encode(), 1), (name.encode("utf-16le"), 2)):
        at = raw.find(encoded)
        while at >= 0:
            after = raw[at + len(encoded):at + len(encoded) + unit]
            if not re.match(rb"[\w$.]", after[:1] or b"\0"):
                return True
            at = raw.find(encoded, at + 1)
    return False


def walk(root, ignore):
    for folder, dirs, files in os.walk(long_path(root)):
        rel = os.path.relpath(folder, long_path(root)).replace(os.sep, "/")
        prefix = "" if rel == "." else rel + "/"
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not any((prefix + d + "/").startswith(i) for i in ignore)]
        for name in files:
            yield prefix + name


def generated_by_expo(root, path):
    """Expo creates top-level android/ and ios/ folders at build time, so ignoring those is right."""
    return path.split("/")[0] in ("android", "ios") and any(os.path.exists(os.path.join(root, c)) for c in EXPO_CONFIG)


def ignored_source(root, files):
    """Native source files that Git ignores, as {path: the rule responsible}. None if Git can't say."""
    wanted = [f for f in files if (f.endswith(SOURCE_EXT) or f.endswith("AndroidManifest.xml")) and not generated_by_expo(root, f)]
    if not wanted:
        return {}
    try:
        run = subprocess.run(["git", "-C", root, "-c", "core.longpaths=true", "-c", "core.quotepath=off",
                              "check-ignore", "-v", "--stdin"],
                             input="\n".join(wanted) + "\n", capture_output=True, encoding="utf-8")
    except OSError:
        return None
    if run.returncode not in (0, 1):
        return None
    out = {}
    for line in run.stdout.splitlines():
        rule, _, path = line.partition("\t")
        out[path] = rule
    return out


def package_of(root, manifest, tree):
    """The package that a manifest's short names (".Foo") belong to."""
    folder = os.path.dirname(os.path.join(long_path(root), manifest.replace("/", os.sep)))
    for _ in range(4):
        for name in ("build.gradle", "build.gradle.kts"):
            path = os.path.join(folder, name)
            if os.path.exists(path):
                with open(path, encoding="utf-8", errors="replace") as f:
                    found = re.search(r"""^\s*namespace\s*=?\s*\(?\s*["']([\w.]+)["']""", f.read(), re.M)
                if found:
                    return found.group(1)
        folder = os.path.dirname(folder)
    return tree.get("package", "")


def declared_components(root, files):
    """Components in the repo's own release manifests, as {class name: (kind, manifest path)}."""
    out = {}
    for path in files:
        if not path.endswith("AndroidManifest.xml") or NON_RELEASE & set(path.split("/")):
            continue
        try:
            tree = ET.parse(os.path.join(long_path(root), path.replace("/", os.sep))).getroot()
        except ET.ParseError:
            continue
        package = package_of(root, path, tree)
        for app in tree.findall("application"):
            for item in app:
                name = item.get(ANDROID + "name", "")
                if item.tag not in ("activity", "service", "receiver", "provider") or not name:
                    continue
                if "$" in name or item.get(TOOLS + "node") in ("remove", "removeAll"):
                    continue
                if name.startswith("."):
                    name = package + name
                elif "." not in name:
                    name = package + "." + name
                out[name] = (item.tag, path)
    return out


def check(build=None, source=None, expect=(), ignore=()):
    """Returns (problems, notes) as lists of strings."""
    problems, notes = [], []
    classes = manifest = None
    if build:
        classes, manifest = read_build(build)
        notes.append(f"{len(classes)} classes in {os.path.basename(build)}")
    components = {}
    if source:
        files = list(walk(source, [i.strip("/").replace("\\", "/") + "/" for i in ignore]))
        ignored = ignored_source(source, files)
        if ignored is None:
            notes.append("not a Git repository, so ignored files weren't checked")
        elif ignored:
            by_rule = {}
            for path, rule in ignored.items():
                by_rule.setdefault(rule, []).append(path)
            for rule, paths in sorted(by_rule.items()):
                problems.append(f"{len(paths)} native source file(s) are ignored by Git ({rule}), so CI builds without them, "
                                f"e.g. {sorted(paths)[0]}")
        else:
            notes.append("no native source files are ignored by Git")
        components = declared_components(source, files)
    if build:
        for name, (kind, path) in sorted(components.items()):
            if not in_manifest(manifest, name):
                problems.append(f"{kind} {name} is declared in {path} but missing from the build's manifest")
            if name not in classes:
                problems.append(f"{kind} {name} is declared in {path} but its code is missing from the build")
        for name in expect:
            if name not in classes:
                problems.append(f"class {name} is missing from the build")
        notes.append(f"{len(components)} declared component(s) and {len(expect)} expected class(es) compared")
        if not components and not expect:
            notes.append("nothing to compare: pass --source or --expect-class")
    return problems, notes


def main(argv=None):
    p = argparse.ArgumentParser(description="Check that an Android build contains the code its source declares.")
    p.add_argument("build", nargs="?", help="the finished .apk or .aab")
    p.add_argument("--source", help="the app's repository")
    p.add_argument("--expect-class", action="append", default=[], metavar="NAME",
                   help="full class name that must be in the build (repeatable; code shrinking may rename classes)")
    p.add_argument("--ignore", action="append", default=[], metavar="DIR",
                   help="source folder to leave out, e.g. a test-only app (repeatable)")
    a = p.parse_args(argv)
    if not a.build and not a.source:
        p.error("give a build, --source, or both")
    if a.expect_class and not a.build:
        p.error("--expect-class needs a build")
    try:
        if a.source and not os.path.isdir(a.source):
            raise ValueError(f"no such folder: {a.source}")
        problems, notes = check(a.build, a.source, a.expect_class, a.ignore)
    except (OSError, ValueError, struct.error, IndexError, zipfile.BadZipFile) as e:
        print(f"COULD NOT CHECK: {e}")
        return 2
    for n in notes:
        print(f"  {n}")
    for x in problems:
        print(f"FAIL  {x}")
    print(f"{len(problems)} problem(s) found" if problems else "PASSED")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
