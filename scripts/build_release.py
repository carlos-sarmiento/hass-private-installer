#!/usr/bin/env python3
"""Build the standalone manual-install release ZIP."""

from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "custom_components/private_installer"
BUNDLE = ROOT / "frontend/dist/private-installer.js"
OUTPUT = ROOT / "private_installer.zip"


def build() -> None:
    """Create a deterministic ZIP with integration contents at archive root."""
    if not BUNDLE.is_file():
        message = "frontend bundle is missing; run npm run build first"
        raise SystemExit(message)
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
    year, month, day, *_sequence = str(manifest["version"]).split(".")
    timestamp = (int(year), int(month), int(day), 0, 0, 0)
    with tempfile.TemporaryDirectory(prefix="private-installer-release-") as temporary:
        stage = Path(temporary) / "private_installer"
        shutil.copytree(
            SOURCE,
            stage,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "frontend"),
        )
        frontend = stage / "frontend"
        frontend.mkdir()
        shutil.copy2(BUNDLE, frontend / BUNDLE.name)
        with zipfile.ZipFile(OUTPUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for source in sorted(path for path in stage.rglob("*") if path.is_file()):
                relative = source.relative_to(stage).as_posix()
                info = zipfile.ZipInfo(relative, date_time=timestamp)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, source.read_bytes())


if __name__ == "__main__":
    build()
