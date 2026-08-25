"""Persistent package metadata storage."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import STORE_KEY, STORE_VERSION
from .models import PackageRecord


class PackageStore:
    """Versioned Home Assistant Store wrapper."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize package storage."""
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, STORE_KEY)
        self.packages: dict[str, PackageRecord] = {}
        self.process_marker: str | None = None
        self.restart_required = False

    async def async_load(self) -> None:
        """Load records and tolerate an absent first-run store."""
        data = await self._store.async_load() or {}
        raw_packages = data.get("packages", {})
        if not isinstance(raw_packages, dict):
            raw_packages = {}
        self.packages = {
            package_id: PackageRecord.from_dict(record)
            for package_id, record in raw_packages.items()
            if isinstance(package_id, str) and isinstance(record, dict)
        }
        marker = data.get("process_marker")
        self.process_marker = marker if isinstance(marker, str) else None
        self.restart_required = data.get("restart_required") is True or any(
            record.restart_required for record in self.packages.values()
        )

    async def async_save(self, process_marker: str) -> None:
        """Save all records immediately."""
        self.process_marker = process_marker
        await self._store.async_save(
            {
                "process_marker": process_marker,
                "restart_required": self.restart_required,
                "packages": {
                    package_id: record.to_dict() for package_id, record in self.packages.items()
                },
            }
        )
