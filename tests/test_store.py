"""Persistent package storage tests."""

from unittest.mock import AsyncMock

from custom_components.private_installer.store import PackageStore


async def test_restart_obligation_loads_and_saves_without_package_records() -> None:
    """Persist global restart state independently of the package mapping."""
    backend = AsyncMock()
    backend.async_load.return_value = {
        "process_marker": "old-process",
        "restart_required": True,
        "packages": {},
    }
    store = PackageStore.__new__(PackageStore)
    store._store = backend
    store.packages = {}
    store.process_marker = None
    store.restart_required = False

    await store.async_load()

    assert store.process_marker == "old-process"
    assert store.restart_required is True
    assert store.packages == {}

    await store.async_save("current-process")

    backend.async_save.assert_awaited_once_with(
        {
            "process_marker": "current-process",
            "restart_required": True,
            "packages": {},
        }
    )
