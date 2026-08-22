"""Recoverable directory swap transactions."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any


class DirectoryTransaction:
    """Journal one target-directory swap."""

    def __init__(
        self,
        operation_id: str,
        target: Path,
        staging: Path,
        journal_directory: Path,
        metadata: dict[str, Any],
    ) -> None:
        """Initialize paths without mutating them."""
        self.operation_id = operation_id
        self.target = target
        self.staging = staging
        self.backup = target.parent / f".{target.name}.{operation_id}.backup"
        self.journal_directory = journal_directory
        self.journal = journal_directory / f"{operation_id}.json"
        self.metadata = metadata
        self.had_target = target.exists()
        self.swapped = False

    def begin(self) -> None:
        """Write the prepared journal."""
        self.journal_directory.mkdir(parents=True, exist_ok=True)
        self._write("prepared")

    def swap(self) -> None:
        """Atomically move old target aside and staging into place."""
        if self.backup.exists():
            shutil.rmtree(self.backup)
        if self.target.exists():
            self.target.rename(self.backup)
        try:
            self.staging.rename(self.target)
        except Exception:
            if self.backup.exists() and not self.target.exists():
                self.backup.rename(self.target)
            raise
        self._write("swapped")
        self.swapped = True

    def commit(self) -> None:
        """Mark committed and remove recovery artifacts."""
        self._write("committed")
        if self.backup.exists():
            shutil.rmtree(self.backup)
        self.journal.unlink(missing_ok=True)

    def rollback(self) -> None:
        """Restore the target to its pre-operation state."""
        if self.swapped:
            if self.target.exists():
                shutil.rmtree(self.target)
            if self.backup.exists():
                self.backup.rename(self.target)
        if self.staging.exists():
            shutil.rmtree(self.staging)
        self.journal.unlink(missing_ok=True)

    def _write(self, phase: str) -> None:
        payload = {
            "operation_id": self.operation_id,
            "phase": phase,
            "target": str(self.target),
            "staging": str(self.staging),
            "backup": str(self.backup),
            "had_target": self.had_target,
            "metadata": self.metadata,
        }
        temporary = self.journal.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        temporary.replace(self.journal)


def recover_transactions(journal_directory: Path, allowed_roots: tuple[Path, ...]) -> list[dict[str, Any]]:
    """Roll back uncommitted filesystem swaps and return previous metadata."""
    restored: list[dict[str, Any]] = []
    if not journal_directory.is_dir():
        return restored
    roots = tuple(root.resolve() for root in allowed_roots)
    for journal in journal_directory.glob("*.json"):
        try:
            payload = json.loads(journal.read_text(encoding="utf-8"))
            target = Path(payload["target"])
            staging = Path(payload["staging"])
            backup = Path(payload["backup"])
            target_resolved = target.parent.resolve() / target.name
            if not any(target_resolved.is_relative_to(root) for root in roots):
                journal.unlink(missing_ok=True)
                continue
            if payload.get("phase") == "committed":
                if backup.exists():
                    shutil.rmtree(backup)
            else:
                if target.exists():
                    shutil.rmtree(target)
                if backup.exists():
                    backup.rename(target)
                metadata = payload.get("metadata")
                if isinstance(metadata, dict):
                    restored.append(metadata)
            if staging.exists():
                shutil.rmtree(staging)
            journal.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            continue
    return restored
