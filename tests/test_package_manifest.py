"""HACS manifest and layout tests."""

import json
from pathlib import Path

import pytest

from custom_components.private_installer.exceptions import (
    InvalidLayoutError,
    InvalidManifestError,
)
from custom_components.private_installer.package_manifest import (
    HacsManifest,
    resolve_integration,
    resolve_plugin,
    validate_manifest_rules,
)


def test_hacs_manifest_is_optional() -> None:
    assert HacsManifest.parse(None) == HacsManifest()


def test_hacs_manifest_parses_install_fields_and_ignores_catalog_fields() -> None:
    manifest = HacsManifest.parse(
        json.dumps(
            {
                "name": "Private Demo",
                "content_in_root": True,
                "homeassistant": "2026.8.0",
                "country": "US",
                "unknown_future_key": 1,
            }
        ).encode()
    )
    assert manifest.name == "Private Demo"
    assert manifest.content_in_root is True
    assert manifest.homeassistant == "2026.8.0"


def test_hacs_manifest_allows_missing_name() -> None:
    assert HacsManifest.parse(b"{}") == HacsManifest()


def test_hacs_manifest_rejects_invalid_name_when_present() -> None:
    with pytest.raises(InvalidManifestError):
        HacsManifest.parse(b'{"name": ""}')


def test_resolve_conventional_integration(tmp_path: Path) -> None:
    source = tmp_path / "custom_components/demo"
    source.mkdir(parents=True)
    (source / "manifest.json").write_text(
        json.dumps({"domain": "demo", "name": "Demo", "version": "1"}),
        encoding="utf-8",
    )
    result = resolve_integration(tmp_path, HacsManifest(), release_zip=False)
    assert result.source == source
    assert result.integration_domain == "demo"


def test_reject_multiple_integrations(tmp_path: Path) -> None:
    (tmp_path / "custom_components/one").mkdir(parents=True)
    (tmp_path / "custom_components/two").mkdir()
    with pytest.raises(InvalidLayoutError):
        resolve_integration(tmp_path, HacsManifest(), release_zip=False)


def test_plugin_prefers_dist_and_copies_directory(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "sample-card.js").write_text("export {};", encoding="utf-8")
    (dist / "style.css").write_text(":host{}", encoding="utf-8")
    result = resolve_plugin(tmp_path, "lovelace-sample-card", HacsManifest())
    assert result.source == dist
    assert result.resource_filename == "sample-card.js"


def test_zip_release_rules() -> None:
    manifest = HacsManifest(name="Demo", zip_release=True, filename="demo.zip")
    validate_manifest_rules(manifest, "integration", "release")
    with pytest.raises(InvalidManifestError):
        validate_manifest_rules(manifest, "plugin", "release")
