"""Persistent identity tests."""

from custom_components.private_installer.models import make_package_id


def test_package_id_ignores_channel_but_includes_type_and_subpath() -> None:
    base = make_package_id("forgejo", "https://forge.example", "o/r", "integration", "")
    assert base == make_package_id("forgejo", "https://forge.example", "o/r", "integration", "")
    assert base != make_package_id("forgejo", "https://forge.example", "o/r", "plugin", "")
    assert base != make_package_id("forgejo", "https://forge.example", "o/r", "integration", "sub")
