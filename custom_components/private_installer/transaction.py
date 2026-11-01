"""Recoverable directory swap transactions."""

from __future__ import annotations

import json
import logging
import os
import shutil
from contextlib import suppress
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)


def _quarantine(journal: Path) -> None:
    """Retain invalid evidence without permanently blocking supported operations."""
    LOGGER.error("Invalid transaction journal quarantined: %s", journal.name)
    journal.replace(journal.with_suffix(".invalid"))


def _sync_directory(path: Path) -> None:
    """Persist directory entry changes on the local HA filesystem."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    _sync_directory(path.parent)


class DirectoryTransaction:
    """Journal one target-directory swap; retain adoption originals indefinitely."""

    def __init__(
        self,
        operation_id: str,
        target: Path,
        staging: Path,
        journal_directory: Path,
        metadata: dict[str, Any],
    ) -> None:
        self.operation_id = operation_id
        self.target = target
        self.staging = staging
        self.backup = target.parent / f".{target.name}.{operation_id}.backup"
        self.journal_directory = journal_directory
        self.journal = journal_directory / f"{operation_id}.json"
        self.metadata = metadata
        self.had_target = target.exists()
        self.committed = False
        self.archive: Path | None = None

    def begin(self) -> None:
        """Write prepared state before touching the original."""
        self.journal_directory.mkdir(parents=True, exist_ok=True)
        if self.backup.exists():
            raise FileExistsError(self.backup)
        if self.archive:
            self.archive.parent.mkdir(parents=True, exist_ok=False)
            _sync_directory(self.archive.parent.parent)
            _sync_directory(self.archive.parent.parent.parent)
            _write_json(self.archive.parent / "audit.json", self.metadata)
        self._write("prepared")

    def swap(self) -> None:
        """Move original aside and atomically install staging."""
        if self.target.exists():
            self.target.rename(self.backup)
            _sync_directory(self.target.parent)
        try:
            self.staging.rename(self.target)
            _sync_directory(self.target.parent)
        except BaseException:
            if self.backup.exists() and not self.target.exists():
                self.backup.rename(self.target)
            raise
        self._write("swapped")

    def commit(self) -> None:
        """Commit only after ownership is persisted; archive originals, never prune."""
        if self.archive:
            self.backup.rename(self.archive)
            _sync_directory(self.backup.parent)
            _sync_directory(self.archive.parent)
        self._write("committed")
        self.committed = True
        if self.archive:
            with suppress(OSError):
                _write_json(
                    self.archive.parent / "audit.json", {**self.metadata, "outcome": "committed"}
                )
        # A committed journal is authoritative: cleanup failure must not roll back.
        with suppress(OSError):
            self._finish_commit()

    def _finish_commit(self) -> None:
        if self.backup.exists():
            if self.archive:
                self.backup.rename(self.archive)
            else:
                shutil.rmtree(self.backup)
        self.journal.unlink(missing_ok=True)

    def rollback(self, finalize: bool = True) -> None:
        """Restore original; optionally keep journal until metadata rollback persists."""
        # Commit replacement may have succeeded even when its directory fsync failed.
        # Never undo files while recovery could still observe a committed marker.
        # If this intent cannot be made durable, leave new files/ownership intact.
        self._write("rolling_back")
        original = self.archive if self.archive and self.archive.exists() else self.backup
        if original.exists():
            if self.target.exists():
                shutil.rmtree(self.target)
            original.rename(self.target)
            _sync_directory(original.parent)
            _sync_directory(self.target.parent)
        elif not self.had_target and not self.staging.exists() and self.target.exists():
            shutil.rmtree(self.target)
        if self.staging.exists():
            shutil.rmtree(self.staging)
        self._write("rolled_back")
        if self.archive:
            with suppress(OSError):
                _write_json(
                    self.archive.parent / "audit.json", {**self.metadata, "outcome": "rolled_back"}
                )
        if finalize:
            self.finish_rollback()

    def finish_rollback(self) -> None:
        """Acknowledge restored ownership metadata."""
        self.journal.unlink(missing_ok=True)

    def _write(self, phase: str) -> None:
        _write_json(
            self.journal,
            {
                "operation_id": self.operation_id,
                "phase": phase,
                "target": str(self.target),
                "staging": str(self.staging),
                "backup": str(self.backup),
                "had_target": self.had_target,
                "archive": str(self.archive) if self.archive else None,
                "metadata": self.metadata,
            },
        )


def recover_transactions(
    journal_directory: Path, allowed_roots: tuple[Path, ...], retain_journals: bool = False
) -> list[dict[str, Any]]:
    """Restore interrupted swaps, retaining journals until ownership is saved."""
    restored: list[dict[str, Any]] = []
    if not journal_directory.is_dir():
        return restored
    roots = tuple(root.resolve() for root in allowed_roots)
    for journal in journal_directory.glob("*.json"):
        try:
            payload = json.loads(journal.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                _quarantine(journal)
                continue
            target = Path(payload["target"])
            staging = Path(payload["staging"])
            backup = Path(payload["backup"])
            if target.parent.resolve() not in roots or target.is_symlink():
                journal.unlink(missing_ok=True)
                continue
            operation_id = journal.stem
            if payload.get("phase") not in {"prepared", "swapped", "committed", "rolling_back", "rolled_back"}:
                _quarantine(journal)
                continue
            if (
                staging != target.parent / f".{target.name}.{operation_id}.staging"
                or backup != target.parent / f".{target.name}.{operation_id}.backup"
            ):
                _quarantine(journal)
                continue
            if staging.is_symlink() or backup.is_symlink():
                _quarantine(journal)
                continue
            transaction = DirectoryTransaction(
                operation_id, target, staging, journal_directory, payload.get("metadata", {})
            )
            transaction.had_target = payload.get("had_target", True)
            if payload.get("archive"):
                archive = Path(payload["archive"])
                expected = journal_directory.parent / "adoptions" / operation_id / "original"
                if archive != expected or any(
                    p.is_symlink() for p in (archive, archive.parent, archive.parent.parent)
                ):
                    _quarantine(journal)
                    continue
                transaction.archive = archive
            if payload.get("phase") == "committed":
                transaction._finish_commit()
            else:
                if payload.get("phase") != "rolled_back":
                    transaction.rollback(finalize=False)
                metadata = payload.get("metadata")
                if isinstance(metadata, dict):
                    restored.append(metadata)
                if not retain_journals:
                    transaction.finish_rollback()
        except OSError:
            # A valid recovery that cannot restore files must block startup.
            # Keep its journal; never serve persisted ownership against wrong code.
            raise
        except ValueError, KeyError, TypeError, AttributeError:
            _quarantine(journal)
            continue
    return restored


def acknowledge_recovery(journal_directory: Path) -> None:
    """Remove only rolled-back journals after metadata restoration is durable."""
    for journal in journal_directory.glob("*.json"):
        try:
            payload = json.loads(journal.read_text(encoding="utf-8"))
        except OSError, ValueError:
            continue
        if isinstance(payload, dict) and payload.get("phase") == "rolled_back":
            journal.unlink()
