"""Durability and cancellation boundary regressions."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.private_installer.manager import PrivateInstallerManager
from custom_components.private_installer.transaction import (
    DirectoryTransaction,
    acknowledge_recovery,
    recover_transactions,
)


async def test_cancelled_io_is_joined_before_caller_rolls_back() -> None:
    started = asyncio.Event()
    finish = asyncio.Event()
    completed: list[str] = []

    async def worker() -> None:
        started.set()
        await finish.wait()
        completed.append("finished")

    task = asyncio.create_task(PrivateInstallerManager._await_io(worker()))
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert completed == ["finished"]


def test_recovery_io_failure_blocks_startup_and_keeps_journal(tmp_path: Path) -> None:
    target = tmp_path / "components" / "demo"
    target.mkdir(parents=True)
    (target / "state").write_text("original")
    staging = target.parent / ".demo.op.staging"
    staging.mkdir()
    (staging / "state").write_text("new")
    transaction = DirectoryTransaction("op", target, staging, tmp_path / "operations", {})
    transaction.begin()
    transaction.swap()

    with patch(
        "custom_components.private_installer.transaction.shutil.rmtree",
        side_effect=OSError("denied"),
    ):
        with pytest.raises(OSError, match="denied"):
            recover_transactions(transaction.journal_directory, (target.parent,), True)
    assert transaction.journal.exists()
    assert (transaction.backup / "state").read_text() == "original"

    recover_transactions(transaction.journal_directory, (target.parent,), True)
    assert (target / "state").read_text() == "original"
    assert transaction.journal.exists()
    acknowledge_recovery(transaction.journal_directory)
    assert not transaction.journal.exists()


def test_failed_commit_marker_restores_original_from_archive(tmp_path: Path) -> None:
    target = tmp_path / "components" / "demo"
    target.mkdir(parents=True)
    (target / "state").write_text("original")
    staging = target.parent / ".demo.op.staging"
    staging.mkdir()
    (staging / "state").write_text("new")
    transaction = DirectoryTransaction("op", target, staging, tmp_path / "operations", {})
    transaction.archive = tmp_path / "adoptions" / "op" / "original"
    transaction.begin()
    transaction.swap()
    with patch.object(transaction, "_write", side_effect=OSError("journal unavailable")):
        with pytest.raises(OSError, match="journal unavailable"):
            transaction.commit()
    assert not transaction.committed
    assert (transaction.archive / "state").read_text() == "original"
    transaction.rollback()
    assert (target / "state").read_text() == "original"


async def test_setup_retries_ownership_restore_before_acknowledging(tmp_path: Path) -> None:
    from tests.test_manager import manager

    installer = manager(tmp_path)
    target = installer.component_directory / "demo"
    target.mkdir()
    (target / "state").write_text("original")
    staging = target.parent / ".demo.op.staging"
    staging.mkdir()
    (staging / "state").write_text("new")
    transaction = DirectoryTransaction(
        "op",
        target,
        staging,
        installer.journal_directory,
        {
            "package_id": "adopted",
            "previous_record": None,
            "previous_restart_required": False,
        },
    )
    transaction.begin()
    transaction.swap()
    installer.store.packages["adopted"] = MagicMock()
    installer.store.async_load = AsyncMock()
    installer.store.async_save = AsyncMock(side_effect=RuntimeError("store offline"))
    installer._clear_restart_state_after_restart = MagicMock()
    installer._load_credentials = MagicMock()
    installer._reconcile_credentials = MagicMock()
    installer.frontend.async_setup = AsyncMock()
    installer.hass.async_create_task = lambda coroutine, _name: coroutine.close()

    with pytest.raises(RuntimeError, match="store offline"):
        await installer.async_setup()
    assert (target / "state").read_text() == "original"
    assert "adopted" not in installer.store.packages
    assert transaction.journal.exists()
    installer.frontend.async_setup.assert_not_awaited()

    installer.store.packages["adopted"] = MagicMock()
    installer.store.async_save = AsyncMock()
    with patch(
        "custom_components.private_installer.manager.async_track_time_interval",
        return_value=lambda: None,
    ):
        await installer.async_setup()
    assert "adopted" not in installer.store.packages
    assert not transaction.journal.exists()
    assert installer.store.restart_required is False
    installer.frontend.async_setup.assert_awaited_once()


def test_invalid_journal_is_quarantined_without_touching_data(tmp_path: Path) -> None:
    directory = tmp_path / "operations"
    directory.mkdir()
    journal = directory / "bad.json"
    journal.write_text("not JSON")
    assert recover_transactions(directory, (tmp_path / "components",)) == []
    assert not journal.exists()
    assert journal.with_suffix(".invalid").read_text() == "not JSON"


async def test_failed_remove_keeps_journal_until_ownership_save_succeeds(tmp_path: Path) -> None:
    from custom_components.private_installer.exceptions import StorageError
    from tests.test_manager import FakeProvider, integration_zip, manager

    installer = manager(tmp_path)
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(integration_zip("1")),
    ):
        installed = await installer.async_install(
            "https://github.com/o/r", "integration", "release"
        )
    target = installer.component_directory / "demo"
    installer.store.async_save = AsyncMock(side_effect=RuntimeError("storage offline"))
    with pytest.raises(RuntimeError, match="storage offline"):
        await installer.async_remove(installed.package_id, confirm=True)
    assert target.exists()
    assert installed.package_id in installer.store.packages
    journals = list(installer.journal_directory.glob("*.json"))
    assert len(journals) == 1
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(integration_zip("1")),
    ):
        with pytest.raises(StorageError, match="Pending transaction"):
            await installer.async_install("https://github.com/o/other", "integration", "release")


@pytest.mark.parametrize("interruption", ["intent", "restored"])
def test_post_commit_replacement_sync_failure_cannot_lose_ownership_recovery(
    tmp_path: Path, interruption: str
) -> None:
    import json

    from custom_components.private_installer import transaction as module

    target = tmp_path / "components/demo"
    target.mkdir(parents=True)
    (target / "state").write_text("original")
    staging = target.parent / ".demo.op.staging"
    staging.mkdir()
    (staging / "state").write_text("new")
    metadata = {"package_id": "adopted", "previous_record": None}
    tx = DirectoryTransaction("op", target, staging, tmp_path / "operations", metadata)
    tx.archive = tmp_path / "adoptions/op/original"
    tx.begin()
    tx.swap()
    real_sync = module._sync_directory

    def fail_commit_directory_sync(path):
        if (
            path == tx.journal_directory
            and json.loads(tx.journal.read_text())["phase"] == "committed"
        ):
            raise OSError("post-replacement fsync failed")
        real_sync(path)

    with patch.object(module, "_sync_directory", side_effect=fail_commit_directory_sync):
        with pytest.raises(OSError, match="post-replacement"):
            tx.commit()
    assert json.loads(tx.journal.read_text())["phase"] == "committed"
    assert not tx.committed

    real_write = tx._write

    def interrupted_write(phase):
        if phase == ("rolling_back" if interruption == "intent" else "rolled_back"):
            raise OSError("rollback interrupted")
        real_write(phase)

    with patch.object(tx, "_write", side_effect=interrupted_write):
        with pytest.raises(OSError, match="rollback interrupted"):
            tx.rollback(False)

    if interruption == "intent":
        # Cannot establish rollback intent: leave the committed new pair intact.
        assert (target / "state").read_text() == "new"
        assert recover_transactions(tx.journal_directory, (target.parent,), True) == []
        assert (tx.archive / "state").read_text() == "original"
    else:
        # Crash after original restore: durable intent forces ownership rollback.
        assert (target / "state").read_text() == "original"
        assert json.loads(tx.journal.read_text())["phase"] == "rolling_back"
        assert recover_transactions(tx.journal_directory, (target.parent,), True) == [metadata]
        assert (target / "state").read_text() == "original"
        assert tx.journal.exists()
        acknowledge_recovery(tx.journal_directory)
        assert not tx.journal.exists()
