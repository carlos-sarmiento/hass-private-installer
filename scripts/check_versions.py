#!/usr/bin/env python3
"""Validate synchronized calendar versions and print the canonical tag."""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = re.compile(
    r"^(?P<year>\d{4})\.(?P<month>0[1-9]|1[0-2])\.(?P<day>0[1-9]|[12]\d|3[01])(?:\.(?P<sequence>[1-9]\d*))?$"
)
JS_VERSION = re.compile(
    r"^(?P<year>\d{4})\.(?P<month>[1-9]|1[0-2])\.(?P<day>[1-9]|[12]\d|3[01])(?:-(?P<sequence>[1-9]\d*))?$"
)


def versions() -> tuple[str, str, str]:
    """Return pyproject, integration, and frontend versions."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    manifest = json.loads(
        (ROOT / "custom_components/private_installer/manifest.json").read_text(encoding="utf-8")
    )
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    return pyproject["project"]["version"], manifest["version"], package["version"]


def validate() -> str:
    """Validate formats, synchronization, and return the canonical tag."""
    python_version, manifest_version, js_version = versions()
    if python_version != manifest_version:
        message = "pyproject.toml and integration manifest versions differ"
        raise SystemExit(message)
    python_match = PYTHON_VERSION.fullmatch(python_version)
    js_match = JS_VERSION.fullmatch(js_version)
    if not python_match or not js_match:
        message = "Versions do not follow calendar-version policy"
        raise SystemExit(message)
    fields = ("year", "month", "day", "sequence")
    for field in fields:
        left = python_match.group(field)
        right = js_match.group(field)
        if field in {"month", "day"}:
            left = str(int(left)) if left else left
        if left != right:
            message = f"Python and JavaScript {field} components differ"
            raise SystemExit(message)
    sequence = f".{python_match.group('sequence')}" if python_match.group("sequence") else ""
    return (
        f"v{python_match.group('year')}.{python_match.group('month')}."
        f"{python_match.group('day')}{sequence}"
    )


def main() -> None:
    """Run version validation."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag", action="store_true")
    arguments = parser.parse_args()
    tag = validate()
    print(tag if arguments.tag else f"versions valid: {tag}")


if __name__ == "__main__":
    main()
