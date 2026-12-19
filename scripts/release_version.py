#!/usr/bin/env python3
# Copyright 2026 tobi-hq Contributors
# SPDX-License-Identifier: Apache-2.0
"""Canonical release version resolver and workspace stamper for Tobi CI/Release.

Uses clean SemVer ``x.x.x`` (MAJOR.MINOR.PATCH) on the ``stable`` channel, and
the dated ``x.x.x.YYYYMMDD`` format on ``nightly`` / ``prerelease`` channels
(appending ``-<short7>`` for tags/installers, PEP 440 ``+g<short7>`` for Python
packages, and ``x.x.x-nightly.YYYYMMDD.<short7>`` for Desktop ``package.json``)
while keeping 16-bit-safe Windows PE build numbers for ``electron-builder``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

_BASE_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_FULL_VERSION_RE = re.compile(r"^(\d+\.\d+\.\d+)(?:\.(\d{8}))?(?:-([0-9a-fA-F]{7,40}))?$")
_PYPROJECT_VERSION_RE = re.compile(r'(?m)^(version\s*=\s*")([^"]+)(")')
_PY_DUNDER_VERSION_RE = re.compile(r'(?m)^(__version__\s*=\s*")([^"]+)(")')

_CHANNELS = ("stable", "nightly", "prerelease")

_PYPROJECT_TARGETS = (
    "pyproject.toml",
    "packages/tobi-core/pyproject.toml",
    "packages/tobi-harness/pyproject.toml",
    "packages/tobi-cli/pyproject.toml",
    "plugins/plan-mode/pyproject.toml",
    "plugins/subagent/pyproject.toml",
)

_DUNDER_TARGETS = (
    "packages/tobi-harness/src/tobi_harness/__init__.py",
    "packages/tobi-cli/src/tobi_cli/__init__.py",
)


def _validate_base_version(base_version: str) -> str:
    val = base_version.strip()
    if not _BASE_VERSION_RE.fullmatch(val):
        raise ValueError(
            f"Invalid --base-version {base_version!r}; expected MAJOR.MINOR.PATCH (x.x.x)"
        )
    return val


def _validate_build_date(build_date: str | None) -> tuple[str, datetime]:
    if not build_date or not build_date.strip():
        now = datetime.now(UTC)
        return now.strftime("%Y%m%d"), now
    val = build_date.strip()
    if not re.fullmatch(r"\d{8}", val):
        raise ValueError(f"Invalid --build-date {build_date!r}; expected YYYYMMDD")
    try:
        dt = datetime.strptime(val, "%Y%m%d").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ValueError(f"Invalid calendar date in --build-date {build_date!r}: {exc}") from exc
    return val, dt


def _validate_commit(commit: str | None) -> str:
    if not commit or not commit.strip():
        return ""
    val = commit.strip()
    if not _COMMIT_SHA_RE.fullmatch(val):
        raise ValueError(f"Invalid --commit {commit!r}; expected 7-40 hex chars")
    return val[:7].lower()


def compute_release_metadata(
    base_version: str,
    build_date: str | None = None,
    channel: str = "stable",
    commit: str | None = None,
) -> dict[str, str]:
    """Compute all version/tag/platform fields for a release or CI check."""
    if channel not in _CHANNELS:
        raise ValueError(f"Unsupported channel {channel!r}; expected one of {_CHANNELS}")
    clean_base = _validate_base_version(base_version)
    clean_date, dt = _validate_build_date(build_date)
    short_sha = _validate_commit(commit)

    if channel == "stable":
        numeric_version = clean_base
        release_version = clean_base
        python_version = clean_base
        desktop_semver = clean_base
    else:
        numeric_version = f"{clean_base}.{clean_date}"
        if short_sha:
            release_version = f"{numeric_version}-{short_sha}"
            python_version = f"{numeric_version}+g{short_sha}"
            pre_tag = "nightly" if channel == "nightly" else "rc"
            desktop_semver = f"{clean_base}-{pre_tag}.{clean_date}.{short_sha}"
        else:
            release_version = numeric_version
            python_version = numeric_version
            if channel == "nightly":
                desktop_semver = f"{clean_base}-nightly.{clean_date}"
            else:
                desktop_semver = f"{clean_base}-rc.{clean_date}"

    tag_name = f"v{release_version}"
    if channel == "stable":
        release_title = f"Tobi v{release_version}"
    elif channel == "nightly":
        release_title = f"Tobi v{release_version} (Nightly)"
    else:
        release_title = f"Tobi v{release_version} (Pre-release)"

    win_build_int = min(65535, max(0, (dt.year - 2020) * 1000 + dt.timetuple().tm_yday))
    return {
        "base_version": clean_base,
        "build_date": clean_date,
        "channel": channel,
        "short_sha": short_sha,
        "numeric_version": numeric_version,
        "python_version": python_version,
        "release_version": release_version,
        "tag_name": tag_name,
        "desktop_semver": desktop_semver,
        "win_build_number": str(win_build_int),
        "is_prerelease": "false" if channel == "stable" else "true",
        "release_title": release_title,
    }


def _replace_once(path: Path, pattern: re.Pattern[str], version: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Expected version target does not exist: {path}")
    text = path.read_text(encoding="utf-8")
    new_text, count = pattern.subn(rf"\g<1>{version}\g<3>", text, count=1)
    if count != 1:
        raise RuntimeError(f"Failed to match version pattern in {path}")
    path.write_text(new_text, encoding="utf-8")


def stamp_workspace(
    root: Path,
    version: str,
    channel: str = "stable",
    commit: str = "",
) -> dict[str, str]:
    """Stamp release version metadata across workspace manifests (for CI builds)."""
    m = _FULL_VERSION_RE.fullmatch(version.strip())
    if not m or (channel != "stable" and not m.group(2)):
        raise ValueError(
            f"Invalid --version {version!r} for channel {channel!r}; "
            "expected x.x.x (stable) or x.x.x.YYYYMMDD[-<shortsha>] (nightly/prerelease)"
        )
    version_sha = m.group(3) or ""
    effective_commit = commit.strip() or version_sha
    if (
        version_sha
        and effective_commit
        and not effective_commit.lower().startswith(version_sha[:7].lower())
    ):
        raise ValueError(
            f"Commit mismatch: --version suffix {version_sha!r} != --commit {effective_commit!r}"
        )

    meta = compute_release_metadata(m.group(1), m.group(2), channel, effective_commit)
    python_version = meta["python_version"]
    release_version = meta["release_version"]
    desktop_semver = meta["desktop_semver"]

    for rel in _PYPROJECT_TARGETS:
        _replace_once(root / rel, _PYPROJECT_VERSION_RE, python_version)

    for rel in _DUNDER_TARGETS:
        _replace_once(root / rel, _PY_DUNDER_VERSION_RE, python_version)

    desktop_pkg = root / "apps" / "desktop" / "package.json"
    if not desktop_pkg.is_file():
        raise FileNotFoundError(f"Missing desktop package.json: {desktop_pkg}")
    pkg_text = desktop_pkg.read_text(encoding="utf-8")
    pkg_obj = json.loads(pkg_text)
    if "version" not in pkg_obj:
        raise RuntimeError(f"Missing 'version' field in {desktop_pkg}")
    pkg_obj["version"] = desktop_semver
    newline = "\r\n" if "\r\n" in pkg_text else "\n"
    trailing = newline if pkg_text.endswith("\n") else ""
    formatted_pkg = json.dumps(pkg_obj, indent=2, ensure_ascii=False)
    if newline != "\n":
        formatted_pkg = formatted_pkg.replace("\n", newline)
    desktop_pkg.write_text(formatted_pkg + trailing, encoding="utf-8")

    version_json_path = root / "apps" / "desktop" / "public" / "version.json"
    version_json_path.parent.mkdir(parents=True, exist_ok=True)
    version_payload = {
        "version": release_version,
        "python_version": python_version,
        "semver": desktop_semver,
        "channel": channel,
        "commit": commit.strip(),
    }
    version_json_path.write_text(
        json.dumps(version_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return meta


def _write_github_output(output_path: Path, data: dict[str, str]) -> None:
    lines = [f"{k}={v}" for k, v in data.items()]
    with output_path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tobi release version helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_resolve = sub.add_parser("resolve", help="Resolve x.x.x.YYYYMMDD release metadata")
    p_resolve.add_argument("--base-version", required=True, help="Base MAJOR.MINOR.PATCH version")
    p_resolve.add_argument("--build-date", default=None, help="UTC YYYYMMDD override")
    p_resolve.add_argument("--channel", choices=_CHANNELS, default="stable")
    p_resolve.add_argument(
        "--commit", default="", help="Git commit SHA (used on nightly/prerelease)"
    )
    p_resolve.add_argument("--github-output", default=None, help="Path to $GITHUB_OUTPUT")

    p_stamp = sub.add_parser("stamp", help="Stamp release version metadata across repo manifests")
    p_stamp.add_argument(
        "--version", required=True, help="x.x.x.YYYYMMDD or x.x.x.YYYYMMDD-<shortsha>"
    )
    p_stamp.add_argument("--channel", choices=_CHANNELS, default="stable")
    p_stamp.add_argument("--commit", default="", help="Git commit SHA")
    p_stamp.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parents[1]),
        help="Workspace root directory (defaults to repository root)",
    )

    args = parser.parse_args(argv)
    try:
        if args.cmd == "resolve":
            meta = compute_release_metadata(
                args.base_version, args.build_date, args.channel, args.commit
            )
            if args.github_output:
                _write_github_output(Path(args.github_output), meta)
            print(json.dumps(meta, indent=2))
            return 0

        if args.cmd == "stamp":
            meta = stamp_workspace(
                Path(args.root).resolve(), args.version, args.channel, args.commit
            )
            print(json.dumps(meta, indent=2))
            return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[release_version] error: {exc}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
