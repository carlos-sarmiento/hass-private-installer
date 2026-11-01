"""Explicit unowned-integration adoption regression contract."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.private_installer.exceptions import (
    InvalidManifestError,
    StorageError,
    TargetCollisionError,
)
from custom_components.private_installer.transaction import (
    DirectoryTransaction,
    acknowledge_recovery,
    recover_transactions,
)
from tests.test_manager import FakeProvider, integration_zip, manager, source_zip

URL = "https://github.com/owner/project"


def original(installer):
    target = installer.component_directory / "demo"
    target.mkdir()
    (target / "manifest.json").write_text(
        json.dumps({"domain": "demo", "name": "Old", "version": "0.9"})
    )
    (target / "unique.txt").write_bytes(b"unique local data")
    (target / ".hidden").write_bytes(b"hidden")
    (target / "data").mkdir()
    (target / "data" / "state").write_bytes(b"persistent state")
    return target


def tree(path):
    return {
        str(file.relative_to(path)): file.read_bytes() for file in path.rglob("*") if file.is_file()
    }


@pytest.mark.parametrize("confirm", [False, None, 1, "true"])
async def test_adopt_without_literal_consent_is_unchanged(tmp_path, confirm):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    with pytest.raises(InvalidManifestError, match="confirmation"):
        await installer.async_adopt(URL, "integration", expected_domain="demo", confirm=confirm)
    assert tree(target) == before
    assert not installer.store.packages
    assert not installer.state_directory.exists()


async def test_normal_install_still_rejects_unmanaged_tree(tmp_path):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(integration_zip("1")),
    ):
        with pytest.raises(TargetCollisionError):
            await installer.async_install(URL, "integration", "release")
    assert tree(target) == before
    assert not installer.store.packages


@pytest.mark.parametrize(
    "domain", ["../demo", "/demo", "demo/../demo", "Demo", "private_installer"]
)
async def test_invalid_confirmed_domain_is_rejected(tmp_path, domain):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    with pytest.raises(InvalidManifestError):
        await installer.async_adopt(URL, "integration", expected_domain=domain, confirm=True)
    assert tree(target) == before


async def test_frontend_adoption_is_rejected(tmp_path):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    with pytest.raises(InvalidManifestError, match="Only integration"):
        await installer.async_adopt(URL, "plugin", expected_domain="demo", confirm=True)
    assert tree(target) == before


@pytest.mark.parametrize(
    "manifest",
    [
        "invalid",
        "[]",
        "{}",
        '{"domain":"other","name":"Old","version":"1"}',
        '{"domain":"demo","name":"Old"}',
    ],
)
async def test_existing_invalid_or_mismatched_manifest_is_preserved(tmp_path, manifest):
    installer = manager(tmp_path)
    target = original(installer)
    (target / "manifest.json").write_text(manifest)
    before = tree(target)
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(integration_zip("1")),
    ):
        with pytest.raises(InvalidManifestError):
            await installer.async_adopt(URL, "integration", expected_domain="demo", confirm=True)
    assert tree(target) == before
    assert not installer.store.packages


@pytest.mark.parametrize(
    "archive",
    [
        integration_zip("1", domain="other"),
        source_zip({"custom_components/demo/manifest.json": "{}"}),
    ],
)
async def test_repository_domain_and_manifest_must_match(tmp_path, archive):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(archive),
    ):
        with pytest.raises(InvalidManifestError):
            await installer.async_adopt(URL, "integration", expected_domain="demo", confirm=True)
    assert tree(target) == before
    assert not installer.store.packages


async def test_other_package_ownership_is_not_bypassed(tmp_path):
    installer = manager(tmp_path)
    provider = FakeProvider(integration_zip("1"))
    with patch(
        "custom_components.private_installer.manager.create_provider", return_value=provider
    ):
        existing = await installer.async_install(
            "https://github.com/another/project", "integration", "release"
        )
        target = installer.component_directory / "demo"
        before = tree(target)
        with pytest.raises(TargetCollisionError, match="owned"):
            await installer.async_adopt(URL, "integration", expected_domain="demo", confirm=True)
    assert tree(target) == before
    assert list(installer.store.packages) == [existing.package_id]


@pytest.mark.parametrize("special", ["file_symlink", "directory_symlink", "target_symlink", "fifo"])
async def test_symlinks_and_special_files_are_rejected(tmp_path, special):
    installer = manager(tmp_path)
    target = original(installer)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("untouched")
    if special == "target_symlink":
        target.rename(tmp_path / "moved")
        target.symlink_to(tmp_path / "moved", target_is_directory=True)
    elif special == "directory_symlink":
        (target / "link").symlink_to(outside, target_is_directory=True)
    elif special == "file_symlink":
        (target / "link").symlink_to(outside / "keep")
    else:
        os.mkfifo(target / "pipe")
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(integration_zip("1")),
    ):
        with pytest.raises(InvalidManifestError):
            await installer.async_adopt(URL, "integration", expected_domain="demo", confirm=True)
    assert (outside / "keep").read_text() == "untouched"
    assert not installer.store.packages


@pytest.mark.parametrize(
    "persistent", ["", ".", "..", "../outside", "state/../outside", "/absolute", "a//b", "a\\b"]
)
async def test_unsafe_persistent_paths_cannot_merge_old_code(tmp_path, persistent):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    provider = FakeProvider(
        integration_zip("1"),
        hacs_manifest=json.dumps({"persistent_directory": persistent}).encode(),
    )
    with patch(
        "custom_components.private_installer.manager.create_provider", return_value=provider
    ):
        with pytest.raises(InvalidManifestError):
            await installer.async_adopt(URL, "integration", expected_domain="demo", confirm=True)
    assert tree(target) == before
    assert not installer.store.packages


async def test_complete_archive_data_and_provenance_survive_updates_and_removal(tmp_path):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    storage = tmp_path / ".storage" / "demo.state"
    storage.parent.mkdir(exist_ok=True)
    storage.write_bytes(b"HA storage unchanged")
    provider = FakeProvider(
        integration_zip("1", persistent_value="upstream"),
        hacs_manifest=b'{"persistent_directory":"data"}',
    )
    with patch(
        "custom_components.private_installer.manager.create_provider", return_value=provider
    ):
        result = await installer.async_adopt(
            URL, "integration", expected_domain="demo", confirm=True, actor_id="test-admin"
        )
        archive = tmp_path / result.adoption_archive
        assert tree(archive) == before
        assert not (target / "unique.txt").exists()
        assert (target / "data/state").read_bytes() == b"persistent state"
        assert result.operation == "adopt" and result.restart_required
        assert result.payload_sha256 == hashlib.sha256(provider.archive).hexdigest()
        assert result.installed_sha is None
        audit = json.loads((archive.parent / "audit.json").read_text())
        assert audit["actor_id"] == "test-admin" and audit["outcome"] == "committed"
        assert audit["record"]["repository_url"] == URL
        assert audit["record"]["payload_sha256"] == result.payload_sha256
        assert audit["record"]["adopted_at"]
        provider.version = "v2"
        provider.archive = integration_zip("2")
        await installer.async_update(result.package_id)
        assert (
            installer.store.packages[result.package_id].adoption_archive == result.adoption_archive
        )
        await installer.async_remove(result.package_id, confirm=True)
    assert tree(archive) == before
    assert storage.read_bytes() == b"HA storage unchanged"
    installer.hass.config_entries.async_remove.assert_not_called()
    installer.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.parametrize("failure", ["swap", "save", "cancel"])
async def test_failure_restores_original_tree_and_unowned_state(tmp_path, failure):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    if failure == "save":
        installer.store.fail_next = True
    if failure == "cancel":
        installer.store.async_save = AsyncMock(side_effect=[asyncio.CancelledError(), None])
    with patch(
        "custom_components.private_installer.manager.create_provider",
        return_value=FakeProvider(integration_zip("1")),
    ):
        if failure == "swap":
            real_swap = DirectoryTransaction.swap

            def swap_then_fail(transaction):
                real_swap(transaction)
                raise OSError("swap interrupted")

            with (
                patch.object(DirectoryTransaction, "swap", swap_then_fail),
                pytest.raises(StorageError),
            ):
                await installer.async_adopt(
                    URL, "integration", expected_domain="demo", confirm=True
                )
        else:
            with pytest.raises(asyncio.CancelledError if failure == "cancel" else StorageError):
                await installer.async_adopt(
                    URL, "integration", expected_domain="demo", confirm=True
                )
    assert tree(target) == before
    assert not installer.store.packages
    assert installer.store.restart_required is False
    assert not list(installer.journal_directory.glob("*.json"))


@pytest.mark.parametrize("phase", ["prepared", "old_moved", "swapped", "archived", "committed"])
def test_adoption_crash_boundaries_preserve_original(tmp_path, phase):
    installer = manager(tmp_path)
    target = original(installer)
    before = tree(target)
    staging = target.parent / ".demo.op.staging"
    staging.mkdir()
    (staging / "new").write_text("new package")
    metadata = {"package_id": "adopted", "previous_record": None}
    tx = DirectoryTransaction("op", target, staging, installer.journal_directory, metadata)
    tx.archive = installer.state_directory / "adoptions/op/original"
    tx.begin()
    if phase == "old_moved":
        target.rename(tx.backup)
    if phase in {"swapped", "archived", "committed"}:
        tx.swap()
    if phase == "archived":
        tx.backup.rename(tx.archive)
    if phase == "committed":
        tx.commit()
    restored = recover_transactions(installer.journal_directory, (target.parent,), True)
    if phase == "committed":
        assert tree(tx.archive) == before
        assert (target / "new").is_file()
        assert not restored
    else:
        assert tree(target) == before
        assert restored == [metadata]
        assert tx.journal.exists()
        acknowledge_recovery(installer.journal_directory)
        assert not tx.journal.exists()
