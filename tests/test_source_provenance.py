"""Immutable source and honest artifact provenance regressions."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, patch

from custom_components.private_installer.models import ResolvedVersion
from tests.test_manager import FakeProvider, integration_zip, manager


async def test_branch_manifest_and_archive_use_resolved_commit(tmp_path: Path) -> None:
    installer = manager(tmp_path)
    provider = FakeProvider(integration_zip("2.0.0"))
    sha = "a" * 40
    provider.resolve_version = AsyncMock(
        return_value=ResolvedVersion(
            ref="main",
            display_version=sha[:12],
            full_sha=sha,
            release_url=None,
            release_notes=None,
        )
    )
    provider.get_file = AsyncMock(return_value=None)
    provider.download_source = AsyncMock(return_value=provider.archive)
    with patch(
        "custom_components.private_installer.manager.create_provider", return_value=provider
    ):
        result = await installer.async_install(
            "https://github.com/owner/project", "integration", "main"
        )
    assert provider.get_file.call_args.args[-1] == sha
    assert provider.download_source.call_args.args[-1] == sha
    assert result.installed_sha == sha
    assert result.payload_sha256 == hashlib.sha256(provider.archive).hexdigest()
