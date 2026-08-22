"""Lovelace resource manager tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from custom_components.private_installer.frontend import FrontendManager


class FakeResources:
    """Model the Home Assistant Lovelace resource collection."""

    def __init__(self, items: list[dict[str, Any]] | None = None) -> None:
        self.store = object()
        self.loaded = False
        self.items = items or []
        self.actions: list[tuple[str, Any]] = []

    async def async_load(self) -> None:
        """Mark resources loaded."""
        self.loaded = True

    def async_items(self) -> list[dict[str, Any]]:
        """Return resource items."""
        return self.items

    async def async_create_item(self, data: dict[str, Any]) -> None:
        """Create a resource."""
        item = {"id": "created", **data}
        self.items.append(item)
        self.actions.append(("create", data))

    async def async_update_item(self, item_id: str, data: dict[str, Any]) -> None:
        """Update a resource."""
        next(item for item in self.items if item["id"] == item_id).update(data)
        self.actions.append(("update", item_id, data))  # type: ignore[arg-type]

    async def async_delete_item(self, item_id: str) -> None:
        """Delete a resource."""
        self.items[:] = [item for item in self.items if item["id"] != item_id]
        self.actions.append(("delete", item_id))


async def test_storage_resources_create_update_and_remove(tmp_path: Any) -> None:
    """Own exactly the package URL namespace in Lovelace storage mode."""
    resources = FakeResources()
    hass = SimpleNamespace(data={"lovelace": SimpleNamespace(resources=resources)})
    frontend = FrontendManager(hass, tmp_path)  # type: ignore[arg-type]

    assert await frontend.async_set_resource("package", "/private_installerfiles/package/card.js?v=1")
    assert await frontend.async_set_resource("package", "/private_installerfiles/package/card.js?v=2")
    assert await frontend.async_remove_resource("package")

    assert resources.loaded
    assert resources.items == []
    assert [action[0] for action in resources.actions] == ["create", "update", "delete"]


async def test_yaml_mode_is_reported_without_mutation(tmp_path: Any) -> None:
    """Leave Lovelace YAML mode untouched so users can add the URL themselves."""
    resources = SimpleNamespace(store=None)
    hass = SimpleNamespace(data={"lovelace": SimpleNamespace(resources=resources)})
    frontend = FrontendManager(hass, tmp_path)  # type: ignore[arg-type]

    assert not await frontend.async_set_resource(
        "package", "/private_installerfiles/package/card.js?v=1"
    )
    assert not await frontend.async_remove_resource("package")
