"""Offline integration requirement tests."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from custom_components.private_installer import requirements as req
from custom_components.private_installer.exceptions import RequirementsError, StorageError
from custom_components.private_installer.manager import PrivateInstallerManager
from tests.test_manager import FakeProvider, manager, source_zip

URL_REQUIREMENT = "demo-model @ https://git.example/owner/demo-model/archive/v2026.09.09.tar.gz"
PINNED_REQUIREMENT = "demo-model==2026.9.9"


class FakeTools:
    """Stand in for pip wheel and uv pip install without network access."""

    def __init__(self, version: str = "2026.9.9") -> None:
        self.version = version
        self.calls: list[list[str]] = []
        self.fail_build = False

    def __call__(self, args: Sequence[str]) -> None:
        args = list(args)
        self.calls.append(args)
        if args[2] == "pip" and args[3] == "wheel":
            if self.fail_build:
                raise RequirementsError("Requirement installation failed: host unreachable")
            wheels = Path(args[args.index("--wheel-dir") + 1])
            (wheels / f"demo_model-{self.version}-py3-none-any.whl").write_bytes(b"wheel")
            (wheels / "pyserde-0.35.1-py3-none-any.whl").write_bytes(b"wheel")
            return
        assert args[2:5] == ["uv", "pip", "install"]
        assert "--no-index" in args
        assert "--offline" in args
        target = Path(args[args.index("--target") + 1])
        target.mkdir(parents=True)
        (target / "demo_model").mkdir()
        (target / f"demo_model-{self.version}.dist-info").mkdir()

    def kinds(self) -> list[str]:
        """Return which tool each call ran."""
        return ["wheel" if call[3] == "wheel" else "install" for call in self.calls]


def integration_with_requirements(version: str, requirements: list[str]) -> bytes:
    """Build an integration archive whose manifest declares requirements."""
    return source_zip(
        {
            "custom_components/demo/manifest.json": json.dumps(
                {
                    "domain": "demo",
                    "name": "Demo",
                    "version": version,
                    "dependencies": ["http"],
                    "requirements": requirements,
                }
            ),
            "custom_components/demo/__init__.py": f'VERSION = "{version}"\n',
        }
    )


def installed_manifest(tmp_path: Path) -> dict:
    """Read the installed demo manifest."""
    return json.loads(
        (tmp_path / "custom_components" / "demo" / "manifest.json").read_text(encoding="utf-8")
    )


def with_tools(instance: PrivateInstallerManager, tools: FakeTools) -> PrivateInstallerManager:
    """Attach fake package tools to a test manager."""
    instance.requirements_runner = tools
    return instance


def serve(provider: FakeProvider):
    """Route every provider lookup to the fake provider."""
    return patch("custom_components.private_installer.manager.create_provider", return_value=provider)


async def install_demo(instance: PrivateInstallerManager, provider: FakeProvider):
    """Install the demo integration from a fake provider."""
    with serve(provider):
        return await instance.async_install(
            "https://github.com/owner/project", "integration", "release", ""
        )


def test_url_requirements_are_never_satisfied_by_the_image() -> None:
    """Home Assistant reinstalls direct-URL requirements on every start."""
    assert not req.image_satisfies(URL_REQUIREMENT)
    assert req.image_satisfies("aiohttp>=3")
    assert not req.image_satisfies("aiohttp<1")
    assert not req.image_satisfies("definitely-not-installed-package==1.0")
    assert req.needs_materialization([URL_REQUIREMENT, "aiohttp>=3"]) == (URL_REQUIREMENT,)


def test_packages_outside_home_assistant_core_are_not_the_image() -> None:
    """Runtime installs share site-packages with the image but do not survive it."""
    # Installed in this environment, but not a Home Assistant core dependency.
    assert req.image_satisfies("pytest>=1") is False
    assert "pytest>=1" in req.needs_materialization(["pytest>=1"])


def test_image_satisfies_ignores_private_installer_site_directories(tmp_path: Path) -> None:
    """A copy Private Installer added must not count as part of the image."""
    site = tmp_path / "site"
    (site / "only_here-1.0.dist-info").mkdir(parents=True)
    (site / "only_here-1.0.dist-info" / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: only-here\nVersion: 1.0\n", encoding="utf-8"
    )
    sys.path.append(str(site))
    try:
        assert not req.image_satisfies("only-here==1.0")
    finally:
        sys.path.remove(str(site))


def test_tool_failure_redacts_credentials_and_truncates(caplog: pytest.LogCaptureFixture) -> None:
    """Package tool stderr cannot leak credentials into the repair issue."""
    stderr = (
        "Collecting demo-model\n"
        "ERROR: Could not fetch https://deploy:"
        + "hunter2secret"
        + "@git.example/owner/demo.tar.gz"
        "?token=abc123&x=1 ghp_" + "a" * 36 + " " + "x" * 400 + "\n"
    ).encode()
    completed = MagicMock(returncode=1, stderr=stderr)
    with (
        patch.object(req.subprocess, "run", return_value=completed),
        pytest.raises(RequirementsError) as raised,
    ):
        req.run_command([sys.executable, "-m", "pip", "wheel", "demo"])

    message = str(raised.value)
    assert message.startswith("Requirement installation failed: ERROR: Could not fetch")
    assert "hunter2secret" not in message
    assert "abc123" not in message
    assert "ghp_" not in message
    assert "https://***@git.example" in message
    assert len(message) <= len("Requirement installation failed: ") + req.MAX_ERROR_DETAIL_LENGTH
    assert message.endswith("...")
    assert "hunter2secret" not in caplog.text
    assert "Collecting demo-model" in caplog.text


def test_tool_failure_without_stderr_reports_exit_status() -> None:
    """A silent failing tool still gives a stable message."""
    completed = MagicMock(returncode=3, stderr=b"\n  \n")
    with (
        patch.object(req.subprocess, "run", return_value=completed),
        pytest.raises(RequirementsError, match="exit status 3"),
    ):
        req.run_command([sys.executable, "-m", "pip", "wheel", "demo"])


def test_invalid_requirement_is_a_public_error() -> None:
    """Bad manifest requirements fail with the stable requirements code."""
    with pytest.raises(RequirementsError):
        req.image_satisfies("not a requirement @@")


def test_materialize_builds_wheels_installs_offline_and_pins_urls(tmp_path: Path) -> None:
    """URL requirements become exact pins backed by a wheel cache and site."""
    tools = FakeTools()
    lock = req.materialize(tmp_path, "pkg", [URL_REQUIREMENT, "aiohttp>=3"], "now", tools)

    assert lock is not None
    assert lock.original == (URL_REQUIREMENT, "aiohttp>=3")
    assert lock.pinned == (PINNED_REQUIREMENT, "aiohttp>=3")
    assert lock.materialized == (PINNED_REQUIREMENT,)
    assert tools.kinds() == ["wheel", "install"]
    assert URL_REQUIREMENT in tools.calls[0]
    assert "aiohttp>=3" not in tools.calls[0]
    assert tools.calls[1][-1] == PINNED_REQUIREMENT
    assert (tmp_path / "pkg" / lock.key / "wheels").is_dir()
    assert req.site_directory(tmp_path, "pkg", lock.key).is_dir()
    assert not list((tmp_path / "pkg" / lock.key).glob(".*"))


def test_materialize_returns_none_when_image_has_everything(tmp_path: Path) -> None:
    """Requirements the image provides are left to the image."""
    tools = FakeTools()
    assert req.materialize(tmp_path, "pkg", ["aiohttp>=3"], "now", tools) is None
    assert tools.calls == []


def test_materialize_reuses_committed_lock_for_same_requirements(tmp_path: Path) -> None:
    """An unchanged requirement list does not rebuild or redownload."""
    tools = FakeTools()
    lock = req.materialize(tmp_path, "pkg", [URL_REQUIREMENT], "now", tools)
    req.write_lock(tmp_path, "pkg", lock)
    tools.calls.clear()

    assert req.materialize(tmp_path, "pkg", [URL_REQUIREMENT], "later", tools) == lock
    assert tools.calls == []


def test_failed_build_leaves_no_partial_cache(tmp_path: Path) -> None:
    """A network failure during the build leaves nothing half-written."""
    tools = FakeTools()
    tools.fail_build = True
    with pytest.raises(RequirementsError):
        req.materialize(tmp_path, "pkg", [URL_REQUIREMENT], "now", tools)
    assert not any(path.is_file() for path in tmp_path.rglob("*"))


def write_rewritten_component(
    components: Path, root: Path, tools: FakeTools, *, commit_lock: bool = True
) -> tuple[Path, req.RequirementsLock]:
    """Install a demo component whose manifest was rewritten to offline pins."""
    lock = req.materialize(root, "pkg", [URL_REQUIREMENT], "now", tools)
    assert lock is not None
    if commit_lock:
        req.write_lock(root, "pkg", lock)
    manifest = components / "demo" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps({"domain": "demo", "dependencies": ["http"], "requirements": [URL_REQUIREMENT]}),
        encoding="utf-8",
    )
    req.rewrite_manifest(manifest, lock, "pkg")
    return manifest, lock


def test_activate_rebuilds_missing_site_offline_and_appends_path(tmp_path: Path) -> None:
    """A new interpreter reinstalls from cached wheels without an index."""
    tools = FakeTools()
    root, components = tmp_path / "requirements", tmp_path / "custom_components"
    _manifest, lock = write_rewritten_component(components, root, tools)
    site = req.site_directory(root, "pkg", lock.key)
    for child in site.iterdir():
        child.rmdir()
    site.rmdir()
    tools.calls.clear()

    try:
        result = req.activate(root, components, tools)
        assert result.activated == [site]
        assert result.fallback == {}
        assert tools.kinds() == ["install"]
        assert sys.path[-1] == str(site)
    finally:
        sys.path.remove(str(site))


def test_activation_failure_restores_original_url_requirement(tmp_path: Path) -> None:
    """Without usable offline requirements, never leave a bare pin for an index."""
    tools = FakeTools()
    root, components = tmp_path / "requirements", tmp_path / "custom_components"
    manifest, _lock = write_rewritten_component(components, root, tools)
    req.prune(root, "pkg", None)  # wheel cache, site, and lock all gone
    tools.calls.clear()

    result = req.activate(root, components, tools)

    assert result.activated == []
    assert result.fallback == {"demo": [URL_REQUIREMENT]}
    content = json.loads(manifest.read_text(encoding="utf-8"))
    assert content["requirements"] == [URL_REQUIREMENT]
    assert content["dependencies"] == ["http"]
    assert "private_installer" not in content
    assert tools.calls == []


def test_activation_rejects_a_lock_for_other_requirements(tmp_path: Path) -> None:
    """A stale lock cannot vouch for a manifest it was not built for."""
    tools = FakeTools()
    root, components = tmp_path / "requirements", tmp_path / "custom_components"
    write_rewritten_component(components, root, tools)
    other = req.RequirementsLock("other", ("x @ https://e/x.tgz",), ("x==1",), ("x==1",), "now")
    req.write_lock(root, "pkg", other)

    result = req.activate(root, components, tools)

    assert result.fallback == {"demo": [URL_REQUIREMENT]}


def test_manifest_requirements_reads_declared_source_after_rewrite(tmp_path: Path) -> None:
    """Rebuilds start from the original URL, not the rewritten pin."""
    manifest, _lock = write_rewritten_component(
        tmp_path / "custom_components", tmp_path / "requirements", FakeTools()
    )
    assert req.manifest_requirements(manifest) == (URL_REQUIREMENT,)


def test_rewrite_manifest_pins_requirements_and_depends_on_private_installer(
    tmp_path: Path,
) -> None:
    """Dependent integrations load after their site directories are active."""
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps({"domain": "demo", "dependencies": ["http"], "requirements": [URL_REQUIREMENT]}),
        encoding="utf-8",
    )
    lock = req.RequirementsLock("key", (URL_REQUIREMENT,), (PINNED_REQUIREMENT,), (PINNED_REQUIREMENT,), "now")

    assert req.rewrite_manifest(path, lock, "pkg")
    content = json.loads(path.read_text(encoding="utf-8"))
    assert content["requirements"] == [PINNED_REQUIREMENT]
    assert content["dependencies"] == ["http", "private_installer"]
    assert content["private_installer"] == {
        "package_id": "pkg",
        "original_requirements": [URL_REQUIREMENT],
        "added_dependency": True,
    }
    assert not req.rewrite_manifest(path, lock, "pkg")

    assert req.rewrite_manifest(path, None)
    restored = json.loads(path.read_text(encoding="utf-8"))
    assert restored == {"domain": "demo", "dependencies": ["http"], "requirements": [URL_REQUIREMENT]}


async def test_install_prepares_offline_requirements_and_rewrites_manifest(
    tmp_path: Path,
) -> None:
    """Installing an integration also installs its requirements persistently."""
    tools = FakeTools()
    instance = with_tools(manager(tmp_path), tools)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))

    result = await install_demo(instance, provider)

    assert result.changed
    content = installed_manifest(tmp_path)
    assert content["requirements"] == [PINNED_REQUIREMENT]
    assert content["dependencies"] == ["http", "private_installer"]
    lock = req.read_lock(instance.requirements_directory, result.package_id)
    assert lock is not None
    assert lock.pinned == (PINNED_REQUIREMENT,)
    assert req.site_directory(instance.requirements_directory, result.package_id, lock.key).is_dir()


async def test_update_with_new_requirement_version_replaces_old_cache(tmp_path: Path) -> None:
    """A new component commit that bumps its requirement swaps the cache."""
    tools = FakeTools()
    instance = with_tools(manager(tmp_path), tools)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))
    result = await install_demo(instance, provider)
    old = req.read_lock(instance.requirements_directory, result.package_id)

    newer = URL_REQUIREMENT.replace("v2026.09.09", "v2026.10.01")
    tools.version = "2026.10.1"
    provider.archive = integration_with_requirements("1.1.0", [newer])
    provider.version = "v1.1.0"
    with serve(provider):
        await instance.async_update(result.package_id)

    new = req.read_lock(instance.requirements_directory, result.package_id)
    assert new is not None and old is not None
    assert new.key != old.key
    assert installed_manifest(tmp_path)["requirements"] == ["demo-model==2026.10.1"]
    assert not (instance.requirements_directory / result.package_id / old.key).exists()


async def test_requirement_failure_aborts_install_without_touching_files(tmp_path: Path) -> None:
    """An unreachable requirement host fails the install transactionally."""
    tools = FakeTools()
    tools.fail_build = True
    instance = with_tools(manager(tmp_path), tools)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))

    with pytest.raises(RequirementsError):
        await install_demo(instance, provider)

    assert not (tmp_path / "custom_components" / "demo").exists()
    assert not list((tmp_path / "custom_components").glob(".demo.*"))
    assert instance.store.packages == {}


async def test_storage_failure_restores_previous_lock(tmp_path: Path) -> None:
    """A rolled-back update keeps the old manifest and its old lock together."""
    tools = FakeTools()
    instance = with_tools(manager(tmp_path), tools)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))
    result = await install_demo(instance, provider)
    old = req.read_lock(instance.requirements_directory, result.package_id)

    tools.version = "2026.10.1"
    provider.archive = integration_with_requirements(
        "1.1.0", [URL_REQUIREMENT.replace("v2026.09.09", "v2026.10.01")]
    )
    provider.version = "v1.1.0"
    instance.store.fail_next = True
    with serve(provider), pytest.raises(StorageError):
        await instance.async_update(result.package_id)

    assert req.read_lock(instance.requirements_directory, result.package_id) == old
    assert installed_manifest(tmp_path)["requirements"] == [PINNED_REQUIREMENT]


async def test_remove_deletes_offline_requirements(tmp_path: Path) -> None:
    """Removing a package removes its wheel cache and site directories."""
    tools = FakeTools()
    instance = with_tools(manager(tmp_path), tools)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))
    result = await install_demo(instance, provider)

    await instance.async_remove(result.package_id, confirm=True)

    assert not (instance.requirements_directory / result.package_id).exists()


async def test_reconcile_backfills_integrations_installed_before_this_feature(
    tmp_path: Path,
) -> None:
    """Existing installs get offline requirements on the next refresh."""
    instance = manager(tmp_path)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))
    instance.requirements_runner = MagicMock(return_value=None)
    # Simulate an install made by a version without offline requirements.
    with patch("custom_components.private_installer.manager.materialize", return_value=None):
        result = await install_demo(instance, provider)
    assert installed_manifest(tmp_path)["requirements"] == [URL_REQUIREMENT]

    tools = with_tools(instance, FakeTools()).requirements_runner
    await instance.async_reconcile_requirements()

    assert installed_manifest(tmp_path)["requirements"] == [PINNED_REQUIREMENT]
    assert req.read_lock(instance.requirements_directory, result.package_id) is not None
    assert tools.kinds() == ["wheel", "install"]
    instance._clear_requirements_issue.assert_called_with(result.package_id)

    tools.calls.clear()
    await instance.async_reconcile_requirements()
    assert tools.calls == []


async def test_reconcile_failure_raises_repair_and_keeps_files(tmp_path: Path) -> None:
    """Offline backfill failures leave the working install untouched."""
    instance = manager(tmp_path)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))
    with patch("custom_components.private_installer.manager.materialize", return_value=None):
        await install_demo(instance, provider)
    tools = FakeTools()
    tools.fail_build = True
    with_tools(instance, tools)

    await instance.async_reconcile_requirements()

    assert installed_manifest(tmp_path)["requirements"] == [URL_REQUIREMENT]
    instance._create_requirements_issue.assert_called_once()

async def test_lost_lock_is_rebuilt_from_the_original_url(tmp_path: Path) -> None:
    """A deleted lock never turns into an index lookup for the pinned name."""
    tools = FakeTools()
    instance = with_tools(manager(tmp_path), tools)
    provider = FakeProvider(integration_with_requirements("1.0.0", [URL_REQUIREMENT]))
    result = await install_demo(instance, provider)
    req.prune(instance.requirements_directory, result.package_id, None)
    tools.calls.clear()

    await instance.async_reconcile_requirements()

    wheel_calls = [call for call in tools.calls if call[3] == "wheel"]
    assert len(wheel_calls) == 1
    assert URL_REQUIREMENT in wheel_calls[0]
    assert PINNED_REQUIREMENT not in wheel_calls[0]
    assert installed_manifest(tmp_path)["requirements"] == [PINNED_REQUIREMENT]


async def test_async_setup_patches_loaded_manifest_on_fallback(hass, tmp_path: Path) -> None:
    """The in-memory integration also falls back before dependents load."""
    from custom_components.private_installer import async_setup

    integration = MagicMock()
    integration.manifest = {"domain": "demo", "requirements": [PINNED_REQUIREMENT]}
    integration.__dict__["requirements"] = [PINNED_REQUIREMENT]
    fallback = req.Activation([], {"demo": [URL_REQUIREMENT]})
    with (
        patch("custom_components.private_installer.activate", return_value=fallback),
        patch(
            "custom_components.private_installer.async_get_custom_components",
            return_value={"demo": integration},
        ),
    ):
        assert await async_setup(hass, {})

    assert integration.manifest["requirements"] == [URL_REQUIREMENT]
    assert "requirements" not in integration.__dict__
