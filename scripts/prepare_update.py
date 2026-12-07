#!/usr/bin/env python3
"""Prepare an offline, full-ZIP-only Sparkle release (Python 3.9+)."""

import argparse
import base64
import binascii
import os
from pathlib import Path, PurePosixPath
import plistlib
import re
import shutil
import stat
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers.expat import ExpatError
import zipfile
import zlib


SPARKLE_NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"
DEFAULT_REPO = "xuan-wei/CLIProxyAPI-QuotaMenu"
BUNDLE_IDENTIFIER = "com.quotamenu.app"
INFO_PATH = "QuotaMenu.app/Contents/Info.plist"
MAX_PLIST_BYTES = 1024 * 1024
ET.register_namespace("sparkle", SPARKLE_NS)


class PreparationError(ValueError):
    """Invalid release input; nothing should be published."""


def validate_inputs(version, build, signature, repo):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
        raise PreparationError("version must be a numeric display version, without a v prefix")
    if not re.fullmatch(r"[1-9][0-9]*", str(build)):
        raise PreparationError("build must be a positive decimal integer, without leading zeroes")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", repo):
        raise PreparationError("repo must be a GitHub owner/repository, not a URL or path")
    try:
        decoded = base64.b64decode(signature, validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError) as exc:
        raise PreparationError("signature must be canonical base64 for a 64-byte Ed25519 signature") from exc
    if len(decoded) != 64 or base64.b64encode(decoded).decode("ascii") != signature:
        raise PreparationError("signature must be canonical base64 for a 64-byte Ed25519 signature")


def validate_member_paths(archive):
    """Inspect names, never extract or execute archive contents."""
    seen = set()
    for member in archive.infolist():
        name = member.orig_filename
        path = PurePosixPath(name)
        parts = name.rstrip("/").split("/")
        if (not name or "\x00" in name or "\\" in name or path.is_absolute()
                or any(part in ("", ".", "..") or ":" in part for part in parts)):
            raise PreparationError("unsafe ZIP member path: {!r}".format(name))
        normalized = str(path).casefold()
        if normalized in seen:
            raise PreparationError("duplicate or case-colliding ZIP member: {!r}".format(name))
        seen.add(normalized)
        if parts[0] not in ("QuotaMenu.app", "__MACOSX"):
            raise PreparationError("ZIP must contain a top-level QuotaMenu.app (unexpected {!r})".format(name))
        if member.flag_bits & 1:
            raise PreparationError("encrypted ZIP members are not supported")
        mode = member.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
            raise PreparationError("unsupported ZIP member type: {!r}".format(name))
        # Framework symlinks normally use targets such as Versions/Current.
        # Reject parent traversal even when lexically inside the bundle: a
        # preceding symlink could otherwise turn it into a real escape.
        if stat.S_ISLNK(mode):
            if member.file_size > 4096:
                raise PreparationError("oversized ZIP symlink: {!r}".format(name))
            try:
                target = archive.read(member).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PreparationError("invalid ZIP symlink target") from exc
            if (not target or target.startswith("/") or ".." in target.split("/")
                    or any(c in target for c in ("\\", "\x00", ":"))):
                raise PreparationError("unsafe ZIP symlink target: {!r}".format(name))


def inspect_archive(path, version, build):
    try:
        with zipfile.ZipFile(path) as archive:
            validate_member_paths(archive)
            try:
                member = archive.getinfo(INFO_PATH)
            except KeyError as exc:
                raise PreparationError("ZIP is missing " + INFO_PATH) from exc
            if member.is_dir() or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG):
                raise PreparationError("Info.plist must be a regular file")
            if member.file_size > MAX_PLIST_BYTES:
                raise PreparationError("Info.plist exceeds the 1 MiB safety limit")
            try:
                info = plistlib.loads(archive.read(member))
            except (plistlib.InvalidFileException, ExpatError, ValueError, TypeError, OverflowError) as exc:
                raise PreparationError("ZIP contains an invalid Info.plist") from exc
            if not isinstance(info, dict):
                raise PreparationError("Info.plist must be a dictionary")
            expected = {
                "CFBundleIdentifier": BUNDLE_IDENTIFIER,
                "CFBundleVersion": str(build),
                "CFBundleShortVersionString": version,
            }
            for key, value in expected.items():
                if not isinstance(info.get(key), str) or info[key] != value:
                    raise PreparationError("Info.plist {} must equal {!r}; found {!r}".format(key, value, info.get(key)))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error) as exc:
        raise PreparationError("archive is not a readable, unencrypted ZIP: {}".format(exc)) from exc


def make_appcast(version, build, signature, repo, length):
    sparkle = lambda name: "{{{}}}{}".format(SPARKLE_NS, name)
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "QuotaMenu Updates"
    ET.SubElement(channel, "link").text = "https://github.com/" + repo
    ET.SubElement(channel, "description").text = "QuotaMenu 稳定版完整 ZIP 更新（不提供增量更新）。"
    ET.SubElement(channel, "language").text = "zh-CN"
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = "QuotaMenu " + version
    ET.SubElement(item, sparkle("version")).text = str(build)
    ET.SubElement(item, sparkle("shortVersionString")).text = version
    ET.SubElement(item, sparkle("minimumSystemVersion")).text = "14.0"
    ET.SubElement(item, "description").text = "QuotaMenu {} 稳定版。下载并安装完整应用更新。".format(version)
    ET.SubElement(item, "enclosure", {
        "url": "https://github.com/{}/releases/download/v{}/QuotaMenu-v{}.zip".format(repo, version, version),
        "length": str(length),
        "type": "application/octet-stream",
        sparkle("edSignature"): signature,
    })
    ET.indent(rss, space="  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True) + b"\n"


def prepare_update(archive, signature, version, build, output=None, repo=DEFAULT_REPO):
    """Return a newly created directory containing the exact ZIP and appcast.xml."""
    validate_inputs(version, build, signature, repo)
    archive = Path(archive).expanduser().absolute()
    if archive.suffix.lower() != ".zip" or archive.is_symlink() or not archive.is_file():
        raise PreparationError("archive must be an existing regular .zip file, not a symlink")
    output = Path(output if output is not None else Path("release") / ("v" + version)).expanduser().absolute()
    if os.path.lexists(output):
        raise PreparationError("output already exists; choose a new directory: {}".format(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".prepare-update-", dir=output.parent))
    try:
        copied_archive = staging / ("QuotaMenu-v{}.zip".format(version))
        # Validate the staged copy, so the feed describes the bytes we output,
        # not a source file that might change between validation and copying.
        shutil.copyfile(archive, copied_archive)
        inspect_archive(copied_archive, version, build)
        feed = make_appcast(version, build, signature, repo, copied_archive.stat().st_size)
        with (staging / "appcast.xml").open("xb") as handle:
            handle.write(feed)
            handle.flush()
            os.fsync(handle.fileno())
        if os.path.lexists(output):
            raise PreparationError("output already exists; refusing to replace it: {}".format(output))
        # The staging directory is a sibling, so the final rename is atomic.
        # Do not run concurrent preparations with the same output path.
        staging.rename(output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path, help="final, already signed full application ZIP")
    parser.add_argument("--signature", required=True, help="base64 Ed25519 signature from Sparkle sign_update")
    parser.add_argument("--version", required=True, help="display version matching CFBundleShortVersionString (no v)")
    parser.add_argument("--build", required=True, help="positive integer matching CFBundleVersion")
    parser.add_argument("--output", type=Path, help="new output directory (default: ./release/vVERSION)")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub owner/repository (default: %(default)s)")
    args = parser.parse_args(argv)
    try:
        output = prepare_update(args.archive, args.signature, args.version, args.build, args.output, args.repo)
    except (PreparationError, OSError) as exc:
        parser.exit(2, "error: {}\n".format(exc))
    print("Prepared {} (full ZIP + appcast.xml; no network requests)".format(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
