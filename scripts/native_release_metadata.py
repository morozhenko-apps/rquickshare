#!/usr/bin/env python3
"""Reconcile exact text-only GitHub release metadata without overwriting it."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from native_release_tag import tag_from_version
from native_release_transport import notes_for, package_name, fedora_names

REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
BASE = "https://download.morozhenko.com/dist/rQuickShare/linux/"


def body(version, revision, note, *, fedora=False):
    # Preserve the existing release-specific compatibility and limitation notices.
    historical = ""
    if version == "0.9.0":
        historical = (
            "\nEarly public Linux release with explicit device consent; "
            "BLE-to-TCP admission security review: https://github.com/morozhenko-apps/rquickshare/issues/8 ."
        )
    elif version in {"1.0.0", "1.0.1"}:
        historical = (
            "\nKnown limitations for this release: BLE-to-TCP admission availability risk "
            "(https://github.com/morozhenko-apps/rquickshare/issues/8); authenticated grouping of "
            "unverified peer routes is not implemented (https://github.com/morozhenko-apps/rquickshare/issues/16). "
            "Neither issue is claimed fixed. Each incoming transfer still requires explicit consent."
        )
    rpm_link = ""
    if fedora:
        rpm, srpm = fedora_names(version, revision)
        rpm_link = (f"Fedora 45 x86_64 (native KDE Wayland package): {BASE}{rpm}\n"
                    f"Corresponding Fedora source RPM: {BASE}{srpm}\n"
                    f"Fedora checksums: {BASE}{rpm}.sha256 and {BASE}{srpm}.sha256\n")
    return (
        note + "\n\n"
        "Independent fork of Martichou/rquickshare (GPLv3). Ubuntu 26.04 amd64.\n"
        f"Download this release (DEB): {BASE}{package_name(version, revision)}\n"
        + rpm_link +
        "The signed flat APT archive uses the same package bytes.\n"
        "Latest supported download: https://morozhenko.com/rquickshare/install/linux\n"
        "No Arch Linux package is provided. Windows and macOS are not shipped. No GitHub binary attachments."
        + historical
    )


def gh(*args):
    result = subprocess.run(["gh", *args], capture_output=True, timeout=120)
    if len(result.stdout) > 16 * 1024 * 1024:
        raise ValueError("Oversized GitHub response")
    return result.returncode, result.stdout


class InventoryUnavailable(ValueError):
    pass


def read(call, repo, tag, title, expected_body):
    matches = []
    for page in range(1, 101):
        code, raw = call("api", "--method", "GET", f"repos/{repo}/releases?per_page=100&page={page}")
        if code:
            raise InventoryUnavailable("Release inventory unavailable")
        rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) > 100 or any(not isinstance(row, dict) for row in rows):
            raise ValueError("Malformed release inventory")
        matches.extend(row for row in rows if row.get("tag_name") == tag)
        if len(rows) < 100:
            break
    else:
        raise ValueError("Incomplete release inventory")
    if not matches:
        return False
    if len(matches) != 1:
        raise ValueError("Ambiguous release metadata")
    row = matches[0]
    if (row.get("name") != title or row.get("body") != expected_body
            or row.get("draft") is not False or row.get("prerelease") is not False
            or row.get("assets") != [] or not isinstance(row.get("published_at"), str)
            or not row["published_at"]):
        raise ValueError("Conflicting existing release metadata")
    return True


def deliver(call, repo, version, revision, note, *, fedora=False):
    if not REPO.fullmatch(repo):
        raise ValueError("Invalid repository identity")
    tag = tag_from_version(version)
    title = "rQuickShare Native " + version
    expected = body(version, revision, note, fedora=fedora)
    if read(call, repo, tag, title, expected):
        return
    with tempfile.TemporaryDirectory(prefix="rqs-notes-") as temp:
        path = Path(temp) / "notes.txt"
        path.write_text(expected, encoding="utf-8")
        try:
            create_code, _ = call("release", "create", tag, "--repo", repo, "--verify-tag",
                                  "--title", title, "--notes-file", str(path))
        except subprocess.TimeoutExpired:
            create_code = None
    # Reconcile ambiguous creation without repeating a mutation.
    for attempt in range(5):
        try:
            if read(call, repo, tag, title, expected):
                return
        except (InventoryUnavailable, subprocess.TimeoutExpired):
            pass
        if attempt < 4:
            time.sleep(3)
    if create_code is None:
        raise ValueError("Release creation timed out; readback not confirmed")
    if create_code:
        raise ValueError("Release creation returned failure; readback not confirmed")
    raise ValueError("Release creation returned success; readback not confirmed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--fedora", action="store_true")
    parser.add_argument("--notes", type=Path, default=Path("release/notes.json"))
    args = parser.parse_args()
    try:
        deliver(gh, args.repository, args.version, args.revision, notes_for(args.notes, args.version)["en"],
                fedora=args.fedora)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
        # Only fixed diagnostic categories are safe for public CI logs.
        safe = {
            "Oversized GitHub response", "Release inventory unavailable",
            "Malformed release inventory", "Incomplete release inventory",
            "Ambiguous release metadata", "Conflicting existing release metadata",
            "Invalid repository identity",
            "Release creation timed out; readback not confirmed",
            "Release creation returned failure; readback not confirmed",
            "Release creation returned success; readback not confirmed",
        }
        detail = str(error) if str(error) in safe else "Invalid input or command execution failure"
        parser.exit(2, f"Native release metadata not verified: {detail}.\n")
    print("Native text-only release metadata verified.")


if __name__ == "__main__":
    main()
