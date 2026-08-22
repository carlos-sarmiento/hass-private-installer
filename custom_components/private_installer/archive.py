"""Bounded, traversal-safe ZIP extraction."""

from __future__ import annotations

import os
import stat
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath

from .const import MAX_ARCHIVE_ENTRIES, MAX_EXTRACTED_BYTES, MAX_FILE_BYTES
from .exceptions import SizeLimitError, UnsafeArchiveError


def _safe_parts(name: str) -> tuple[str, ...]:
    """Return safe normalized archive path parts."""
    if "\0" in name or "\\" in name or name.startswith("/"):
        raise UnsafeArchiveError(f"Unsafe archive path: {name!r}")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise UnsafeArchiveError(f"Unsafe archive path: {name!r}")
    return path.parts


def extract_zip(content: bytes, destination: Path, *, strip_common_root: bool) -> None:
    """Extract a ZIP after validating every entry and aggregate size."""
    try:
        archive = zipfile.ZipFile(BytesIO(content))
    except zipfile.BadZipFile as err:
        raise UnsafeArchiveError("Downloaded content is not a valid ZIP") from err

    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            raise SizeLimitError("Archive contains more than 20,000 entries")

        parsed: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []
        seen: set[str] = set()
        total = 0
        for entry in entries:
            if entry.flag_bits & 0x1:
                raise UnsafeArchiveError("Encrypted ZIP entries are not supported")
            mode = entry.external_attr >> 16
            if stat.S_ISLNK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode):
                raise UnsafeArchiveError(f"Special archive entry rejected: {entry.filename!r}")
            parts = _safe_parts(entry.filename.rstrip("/")) if entry.filename.rstrip("/") else ()
            if not parts:
                continue
            key = "/".join(parts).casefold()
            if key in seen:
                raise UnsafeArchiveError(f"Duplicate archive path: {entry.filename!r}")
            seen.add(key)
            if entry.file_size > MAX_FILE_BYTES:
                raise SizeLimitError(f"Archive file exceeds 50 MiB: {entry.filename!r}")
            total += entry.file_size
            if total > MAX_EXTRACTED_BYTES:
                raise SizeLimitError("Archive expands beyond 300 MiB")
            parsed.append((entry, parts))

        common_root: str | None = None
        if strip_common_root and parsed:
            first = parsed[0][1][0]
            if all(parts[0] == first for _, parts in parsed):
                common_root = first

        destination.mkdir(parents=True, exist_ok=True)
        for entry, original_parts in parsed:
            parts = original_parts[1:] if common_root else original_parts
            if not parts:
                continue
            target = destination.joinpath(*parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("wb") as output:
                while chunk := source.read(64 * 1024):
                    output.write(chunk)

        root = destination.resolve()
        for path in destination.rglob("*"):
            if os.path.commonpath((root, path.resolve())) != str(root):
                raise UnsafeArchiveError("Extracted path escaped destination")
