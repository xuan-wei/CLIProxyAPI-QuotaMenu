#!/usr/bin/env python3
"""Offline tests; all ZIPs and plist data are synthetic, no signing keys needed."""

import base64
import importlib.util
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import warnings
import xml.etree.ElementTree as ET
import zipfile


SCRIPT = Path(__file__).with_name("prepare_update.py")
SPEC = importlib.util.spec_from_file_location("prepare_update", SCRIPT)
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)
SIGNATURE = base64.b64encode(bytes(range(64))).decode("ascii")
NS = {"sparkle": prepare.SPARKLE_NS}


class PrepareUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.archive = self.root / "input.zip"
        self.output = self.root / "prepared"
        self.info = {
            "CFBundleIdentifier": "com.quotamenu.app",
            "CFBundleVersion": "42",
            "CFBundleShortVersionString": "1.2.3",
        }
        self.write_zip()

    def write_zip(self, info=None, extra=(), plist_bytes=None, include_plist=True):
        with zipfile.ZipFile(self.archive, "w", zipfile.ZIP_DEFLATED) as archive:
            if include_plist:
                archive.writestr(prepare.INFO_PATH, plist_bytes if plist_bytes is not None else plistlib.dumps(self.info if info is None else info))
            # The script must not attempt to run or parse executable contents.
            archive.writestr("QuotaMenu.app/Contents/MacOS/QuotaMenu", b"synthetic, not an executable")
            for name, data in extra:
                archive.writestr(name, data)

    def run_prepare(self, **kwargs):
        args = dict(archive=self.archive, signature=SIGNATURE, version="1.2.3", build="42", output=self.output)
        args.update(kwargs)
        return prepare.prepare_update(**args)

    def assert_rejected(self, **kwargs):
        with self.assertRaises((prepare.PreparationError, OSError)):
            self.run_prepare(**kwargs)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob(".prepare-update-*")))

    def test_full_zip_and_standard_rss(self):
        result = self.run_prepare()
        self.assertEqual(result, self.output)
        archive = self.output / "QuotaMenu-v1.2.3.zip"
        self.assertEqual(archive.read_bytes(), self.archive.read_bytes())
        self.assertEqual({p.name for p in self.output.iterdir()}, {archive.name, "appcast.xml"})
        root = ET.parse(self.output / "appcast.xml").getroot()
        self.assertEqual(root.tag, "rss")
        self.assertEqual(root.attrib, {"version": "2.0"})
        item = root.find("channel/item")
        self.assertEqual(len(root.findall("channel/item")), 1)
        self.assertEqual(item.findtext("sparkle:version", namespaces=NS), "42")
        self.assertEqual(item.findtext("sparkle:shortVersionString", namespaces=NS), "1.2.3")
        self.assertEqual(item.findtext("sparkle:minimumSystemVersion", namespaces=NS), "14.0")
        self.assertEqual(item.find("enclosure").attrib, {
            "url": "https://github.com/xuan-wei/CLIProxyAPI-QuotaMenu/releases/download/v1.2.3/QuotaMenu-v1.2.3.zip",
            "length": str(self.archive.stat().st_size),
            "type": "application/octet-stream",
            "{" + prepare.SPARKLE_NS + "}edSignature": SIGNATURE,
        })
        self.assertFalse(any("delta" in element.tag.lower() for element in root.iter()))

    def test_binary_plist(self):
        self.write_zip(plist_bytes=plistlib.dumps(self.info, fmt=plistlib.FMT_BINARY))
        self.run_prepare()

    def test_custom_repository(self):
        self.run_prepare(repo="example/test-repo")
        item = ET.parse(self.output / "appcast.xml").find("channel/item")
        self.assertIn("github.com/example/test-repo/releases/download/", item.find("enclosure").get("url"))

    def test_default_output_directory(self):
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            self.assertEqual(self.run_prepare(output=None).resolve(), (self.root / "release/v1.2.3").resolve())
        finally:
            os.chdir(previous)

    def test_invalid_signatures(self):
        for signature in ("", "bad!", "é", " " + SIGNATURE, SIGNATURE + "\n", SIGNATURE.rstrip("="),
                          base64.b64encode(b"short").decode(), base64.b64encode(bytes(65)).decode()):
            with self.subTest(signature=signature):
                self.assert_rejected(signature=signature)

    def test_invalid_version_and_build(self):
        for version in ("v1.2.3", "../1", "1/2", "1.2-beta", "1&2", "", "1.0\n"):
            with self.subTest(version=version):
                self.assert_rejected(version=version)
        for build in ("0", "-1", "1.0", "042", "42\n", "", "../42"):
            with self.subTest(build=build):
                self.assert_rejected(build=build)

    def test_invalid_repo(self):
        for repo in ("https://github.com/a/b", "a/b/c", "../b", "a/../b", "a/b?x=y", "a/b\n"):
            with self.subTest(repo=repo):
                self.assert_rejected(repo=repo)

    def test_reject_non_zip_extension(self):
        other = self.root / "archive.dmg"
        other.write_bytes(self.archive.read_bytes())
        self.assert_rejected(archive=other)

    def test_reject_missing_directory_and_symlink_archive(self):
        self.assert_rejected(archive=self.root / "missing.zip")
        directory = self.root / "directory.zip"
        directory.mkdir()
        self.assert_rejected(archive=directory)
        link = self.root / "link.zip"
        link.symlink_to(self.archive)
        self.assert_rejected(archive=link)

    def test_reject_invalid_zip_bytes(self):
        self.archive.write_bytes(b"not a zip")
        self.assert_rejected()

    def test_missing_or_wrong_bundle_metadata(self):
        for key in self.info:
            for value in (None, "wrong", 42, ""):
                with self.subTest(key=key, value=value):
                    info = dict(self.info)
                    if value is None:
                        del info[key]
                    else:
                        info[key] = value
                    self.write_zip(info=info)
                    self.assert_rejected()

    def test_invalid_plists(self):
        for data in (b"not plist", b"<?xml version='1.0'?><plist><dict>", plistlib.dumps(["not a dict"])):
            with self.subTest(data=data):
                self.write_zip(plist_bytes=data)
                self.assert_rejected()

    def test_missing_or_oversized_plist(self):
        self.write_zip(include_plist=False)
        self.assert_rejected()
        self.write_zip(plist_bytes=b"x" * (prepare.MAX_PLIST_BYTES + 1))
        self.assert_rejected()

    def test_unsafe_zip_paths(self):
        for name in ("../outside", "/absolute", "QuotaMenu.app/../outside", "QuotaMenu.app//file",
                     "QuotaMenu.app/./file", "QuotaMenu.app\\file", "C:/file", "Other.app/Contents/Info.plist"):
            with self.subTest(name=name):
                self.write_zip(extra=[(name, b"unsafe")])
                self.assert_rejected()

    def test_duplicate_and_case_colliding_names(self):
        for name in (prepare.INFO_PATH, prepare.INFO_PATH.upper()):
            with self.subTest(name=name), warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                self.write_zip(extra=[(name, plistlib.dumps(self.info))])
                self.assert_rejected()

    def symlink_entry(self, name):
        entry = zipfile.ZipInfo(name)
        entry.create_system = 3
        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        return entry

    def test_framework_relative_symlink_and_metadata_are_allowed(self):
        self.write_zip(extra=[
            ("__MACOSX/QuotaMenu.app/._Contents", b"metadata"),
            (self.symlink_entry("QuotaMenu.app/Contents/Frameworks/Sparkle.framework/Versions/Current"), b"B"),
            (self.symlink_entry("QuotaMenu.app/Contents/Frameworks/Sparkle.framework/Sparkle"), b"Versions/Current/Sparkle"),
        ])
        self.run_prepare()

    def test_reject_escaping_symlink(self):
        for target in (b"/etc/passwd", b"../../../outside", b"..\\outside", b"C:/outside", b""):
            with self.subTest(target=target):
                self.write_zip(extra=[(self.symlink_entry("QuotaMenu.app/Contents/link"), target)])
                self.assert_rejected()

    def test_reject_symlink_plist(self):
        self.write_zip(include_plist=False, extra=[(self.symlink_entry(prepare.INFO_PATH), b"real.plist")])
        self.assert_rejected()

    def test_reject_parent_traversal_even_inside_bundle(self):
        self.write_zip(extra=[(self.symlink_entry("QuotaMenu.app/Contents/link"), b"../Resources")])
        self.assert_rejected()

    def test_reject_special_file_and_directory_plist(self):
        special = zipfile.ZipInfo("QuotaMenu.app/Contents/special")
        special.create_system = 3
        special.external_attr = (stat.S_IFIFO | 0o600) << 16
        self.write_zip(extra=[(special, b"")])
        self.assert_rejected()
        directory = zipfile.ZipInfo(prepare.INFO_PATH)
        directory.create_system = 3
        directory.external_attr = (stat.S_IFDIR | 0o755) << 16
        self.write_zip(include_plist=False, extra=[(directory, plistlib.dumps(self.info))])
        self.assert_rejected()

    def test_staged_bytes_are_checked_instead_of_source(self):
        copyfile = prepare.shutil.copyfile

        def replace_source_after_copy(source, destination):
            result = copyfile(source, destination)
            self.archive.write_bytes(b"source changed after staging")
            return result

        original = self.archive.read_bytes()
        with mock.patch.object(prepare.shutil, "copyfile", replace_source_after_copy):
            self.run_prepare()
        self.assertEqual((self.output / "QuotaMenu-v1.2.3.zip").read_bytes(), original)
        enclosure = ET.parse(self.output / "appcast.xml").find("channel/item/enclosure")
        self.assertEqual(enclosure.get("length"), str(len(original)))

    def test_rename_failure_leaves_no_partial_output(self):
        with mock.patch.object(Path, "rename", side_effect=OSError("simulated rename failure")):
            self.assert_rejected()

    def test_existing_output_directory_is_unchanged(self):
        self.output.mkdir()
        marker = self.output / "keep"
        marker.write_bytes(b"unchanged")
        with self.assertRaises(prepare.PreparationError):
            self.run_prepare()
        self.assertEqual(marker.read_bytes(), b"unchanged")
        self.assertEqual(list(self.output.iterdir()), [marker])

    def test_existing_empty_directory_file_or_dangling_symlink_rejected(self):
        self.output.mkdir()
        with self.assertRaises(prepare.PreparationError):
            self.run_prepare()
        self.output.rmdir()
        self.output.write_bytes(b"keep")
        with self.assertRaises(prepare.PreparationError):
            self.run_prepare()
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.output.unlink()
        self.output.symlink_to(self.root / "missing")
        with self.assertRaises(prepare.PreparationError):
            self.run_prepare()
        self.assertTrue(self.output.is_symlink())

    def test_failure_cleans_staging_and_does_not_create_output(self):
        with mock.patch.object(prepare, "make_appcast", side_effect=OSError("simulated write failure")):
            self.assert_rejected()

    def test_output_only_appears_when_complete(self):
        rename = Path.rename
        seen = []

        def check(staging, destination):
            self.assertFalse(self.output.exists())
            self.assertTrue((staging / "appcast.xml").is_file())
            self.assertEqual((staging / "QuotaMenu-v1.2.3.zip").read_bytes(), self.archive.read_bytes())
            seen.append(True)
            return rename(staging, destination)

        with mock.patch.object(Path, "rename", check):
            self.run_prepare()
        self.assertEqual(seen, [True])

    def test_cli_success(self):
        process = subprocess.run([
            sys.executable, "-I", str(SCRIPT), "--archive", str(self.archive), "--signature", SIGNATURE,
            "--version", "1.2.3", "--build", "42", "--output", str(self.output),
            "--repo", prepare.DEFAULT_REPO,
        ], capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue((self.output / "appcast.xml").is_file())

    def test_cli_invalid_input_is_clear_without_traceback(self):
        self.write_zip(plist_bytes=b"<?xml version='1.0'?><plist><dict>")
        process = subprocess.run([
            sys.executable, "-I", str(SCRIPT), "--archive", str(self.archive), "--signature", SIGNATURE,
            "--version", "1.2.3", "--build", "42", "--output", str(self.output),
        ], capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, 2)
        self.assertIn("error:", process.stderr)
        self.assertNotIn("Traceback", process.stderr)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
