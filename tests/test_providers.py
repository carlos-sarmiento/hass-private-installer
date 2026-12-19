"""Provider client contract tests."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.private_installer.exceptions import (
    AuthenticationError,
    DownloadError,
    ReleaseNotFoundError,
    SizeLimitError,
)
from custom_components.private_installer.models import Credential, RepositoryRef
from custom_components.private_installer.providers import ProviderClient


class FakeContent:
    """Expose queued response chunks as an aiohttp-style stream."""

    def __init__(self, chunks: tuple[bytes, ...]) -> None:
        self.chunks = chunks

    async def iter_chunked(self, _size: int):
        """Yield response chunks."""
        for chunk in self.chunks:
            yield chunk


@dataclass
class FakeResponse:
    """Small subset of aiohttp.ClientResponse used by ProviderClient."""

    status: int = 200
    url: str = "https://api.github.com/test"
    payload: Any = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    chunks: tuple[bytes, ...] = ()
    released: bool = False

    def __post_init__(self) -> None:
        self.content = FakeContent(self.chunks)

    async def json(self) -> Any:
        """Return the configured JSON payload."""
        return self.payload

    def release(self) -> None:
        """Record response release."""
        self.released = True


class FakeSession:
    """Return responses in request order and record request details."""

    def __init__(self, *responses: FakeResponse) -> None:
        self.responses = deque(responses)
        self.requests: list[tuple[str, dict[str, Any]]] = []

    async def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """Return the next response."""
        self.requests.append((url, kwargs))
        response = self.responses.popleft()
        response.url = url
        return response


def credential(provider: str = "github") -> Credential:
    """Create a provider credential."""
    return Credential(
        subentry_id="credential-1",
        provider=provider,
        base_url="https://github.com" if provider == "github" else "https://git.example.test",
        token="secret-token",
    )


def repository(provider: str = "github") -> RepositoryRef:
    """Create a repository reference."""
    base_url = "https://github.com" if provider == "github" else "https://git.example.test"
    return RepositoryRef(
        provider=provider,
        base_url=base_url,
        owner="owner",
        repository="project",
        repository_url=f"{base_url}/owner/project",
    )


async def test_github_release_and_branch_resolution() -> None:
    """Normalize GitHub releases and branch heads."""
    session = FakeSession(
        FakeResponse(
            payload={
                "tag_name": "v2.0.0",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/owner/project/releases/tag/v2.0.0",
                "body": "Release notes",
                "assets": [{"name": "project.zip", "url": "https://api.github.com/assets/1"}],
            }
        ),
        FakeResponse(
            payload={
                "commit": {
                    "sha": "0123456789abcdef",
                    "html_url": "https://github.com/owner/project/commit/0123456789abcdef",
                    "commit": {"message": "Branch commit"},
                }
            }
        ),
    )
    client = ProviderClient(session, credential())  # type: ignore[arg-type]

    release = await client.resolve_version(repository(), "release")
    branch = await client.resolve_version(repository(), "main")

    assert release.display_version == "v2.0.0"
    assert release.assets[0]["name"] == "project.zip"
    assert branch.display_version == "0123456789ab"
    assert branch.full_sha == "0123456789abcdef"
    assert branch.release_notes == "Branch commit"
    assert session.requests[1][0].endswith("/repos/owner/project/branches/main")


async def test_forgejo_release_archive_and_asset_contract() -> None:
    """Use Forgejo API paths and token authentication for binary content."""
    session = FakeSession(
        FakeResponse(payload={"tag_name": "v1", "assets": []}),
        FakeResponse(chunks=(b"archive",)),
        FakeResponse(chunks=(b"asset",)),
    )
    client = ProviderClient(session, credential("forgejo"))  # type: ignore[arg-type]

    release = await client.resolve_version(repository("forgejo"), "release")
    archive = await client.download_source(repository("forgejo"), release.ref)
    asset = await client.download_asset(
        {"browser_download_url": "https://git.example.test/api/packages/release.zip"}
    )

    assert release.display_version == "v1"
    assert archive == b"archive"
    assert asset == b"asset"
    assert session.requests[0][0].endswith("/api/v1/repos/owner/project/releases/latest")
    assert session.requests[1][0].endswith("/api/v1/repos/owner/project/archive/v1.zip")
    assert session.requests[1][1]["headers"]["Authorization"] == "token secret-token"
    assert session.requests[2][1]["headers"]["Authorization"] == "token secret-token"


async def test_cross_origin_redirect_strips_token() -> None:
    """Never forward a GitHub token to an archive CDN."""
    session = FakeSession(
        FakeResponse(status=302, headers={"Location": "https://codeload.github.com/archive.zip"}),
        FakeResponse(chunks=(b"zip",)),
    )
    client = ProviderClient(session, credential())  # type: ignore[arg-type]

    content = await client.download_source(repository(), "v1")

    assert content == b"zip"
    assert session.requests[0][1]["headers"]["Authorization"] == "Bearer secret-token"
    assert "Authorization" not in session.requests[1][1]["headers"]


@pytest.mark.parametrize("status", [401, 403])
async def test_authentication_failures(status: int) -> None:
    """Map provider auth failures to a stable public exception."""
    client = ProviderClient(FakeSession(FakeResponse(status=status)), credential())  # type: ignore[arg-type]

    with pytest.raises(AuthenticationError):
        await client.validate()


async def test_missing_latest_release_has_release_error() -> None:
    """Distinguish a missing stable release from a missing repository."""
    client = ProviderClient(FakeSession(FakeResponse(status=404)), credential())  # type: ignore[arg-type]

    with pytest.raises(ReleaseNotFoundError):
        await client.resolve_version(repository(), "release")


async def test_retryable_response_is_retried() -> None:
    """Retry transient provider failures before surfacing an error."""
    session = FakeSession(FakeResponse(status=503), FakeResponse(payload={"login": "owner"}))
    client = ProviderClient(session, credential())  # type: ignore[arg-type]

    with patch("custom_components.private_installer.providers.asyncio.sleep", new=AsyncMock()) as sleep:
        await client.validate()

    sleep.assert_awaited_once_with(1.0)
    assert len(session.requests) == 2


async def test_download_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop streaming as soon as the configured download bound is crossed."""
    monkeypatch.setattr("custom_components.private_installer.providers.MAX_DOWNLOAD_BYTES", 3)
    client = ProviderClient(
        FakeSession(FakeResponse(chunks=(b"12", b"34"))), credential()
    )  # type: ignore[arg-type]

    with pytest.raises(SizeLimitError):
        await client.download("https://api.github.com/assets/1")


async def test_redirect_limit() -> None:
    """Reject redirect loops deterministically."""
    session = FakeSession(
        *(FakeResponse(status=302, headers={"Location": "/again"}) for _ in range(6))
    )
    client = ProviderClient(session, credential())  # type: ignore[arg-type]

    with pytest.raises(DownloadError, match="redirect"):
        await client.download("https://api.github.com/start")


async def test_https_to_http_redirect_is_refused() -> None:
    """Never follow a redirect that downgrades to plain HTTP."""
    session = FakeSession(
        FakeResponse(status=302, headers={"Location": "http://codeload.github.com/archive.zip"}),
        FakeResponse(chunks=(b"zip",)),
    )
    client = ProviderClient(session, credential())  # type: ignore[arg-type]

    with pytest.raises(DownloadError, match="non-HTTPS"):
        await client.download_source(repository(), "v1")

    assert len(session.requests) == 1


async def test_repository_segments_are_quoted() -> None:
    """Quote owner and repository names that reach API paths from storage."""
    session = FakeSession(FakeResponse(payload={"private": True, "default_branch": "main"}))
    client = ProviderClient(session, credential("forgejo"))  # type: ignore[arg-type]
    ref = RepositoryRef(
        provider="forgejo",
        base_url="https://git.example.test",
        owner="own/er",
        repository="pro?ject#x",
        repository_url="https://git.example.test/own/er/project",
    )

    await client.repository(ref)

    assert session.requests[0][0] == (
        "https://git.example.test/api/v1/repos/own%2Fer/pro%3Fject%23x"
    )
