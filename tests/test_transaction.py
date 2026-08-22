"""Filesystem transaction recovery tests."""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.private_installer.transaction import (
    DirectoryTransaction,
    recover_transactions,
)


def test_rollback_before_swap_keeps_original_target(tmp_path: Path) -> None:
    """Do not delete a target when failure happens after journal preparation."""
    target = tmp_path / "packages" / "demo"
    staging = tmp_path / "packages" / ".demo.op.staging"
    journal = tmp_path / "journal"
    target.mkdir(parents=True)
    staging.mkdir()
    (target / "state").write_text("original")
    transaction = DirectoryTransaction("op", target, staging, journal, {})

    transaction.begin()
    transaction.rollback()

    assert (target / "state").read_text() == "original"
    assert not staging.exists()


def test_startup_recovery_restores_backup_and_metadata(tmp_path: Path) -> None:
    """Roll back a crash after directory swap and expose previous state."""
    root = tmp_path / "packages"
    target = root / "demo"
    staging = root / ".demo.op.staging"
    journal = tmp_path / "journal"
    target.mkdir(parents=True)
    staging.mkdir()
    (target / "state").write_text("original")
    (staging / "state").write_text("new")
    previous = {"package_id": "package", "previous_record": {"installed_version": "v1"}}
    transaction = DirectoryTransaction("op", target, staging, journal, previous)
    transaction.begin()
    transaction.swap()

    restored = recover_transactions(journal, (root,))

    assert restored == [previous]
    assert (target / "state").read_text() == "original"
    assert not transaction.backup.exists()
    assert not transaction.journal.exists()


def test_recovery_ignores_target_outside_allowed_roots(tmp_path: Path) -> None:
    """Never mutate a journal target outside managed package roots."""
    journal = tmp_path / "journal"
    journal.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "state").write_text("keep")
    payload = {
        "target": str(outside),
        "staging": str(tmp_path / "staging"),
        "backup": str(tmp_path / "backup"),
        "phase": "swapped",
        "metadata": {"package_id": "bad"},
    }
    (journal / "bad.json").write_text(json.dumps(payload))

    assert recover_transactions(journal, (tmp_path / "managed",)) == []
    assert (outside / "state").read_text() == "keep"
    assert not (journal / "bad.json").exists()
