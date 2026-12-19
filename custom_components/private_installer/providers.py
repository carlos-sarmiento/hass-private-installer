"""Authenticated GitHub and Forgejo provider clients."""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout

from .const import MAX_DOWNLOAD_BYTES, PROVIDER_FORGEJO, PROVIDER_GITHUB
from .exceptions import (
    AuthenticationError,
    BranchNotFoundError,
    DownloadError,
    ReleaseNotFoundError,
    RepositoryNotFoundError,
    SizeLimitError,
)
from .models import Credential, RepositoryRef, ResolvedVersion

RETRY_STATUSES = frozenset({429, 502, 503, 504})


@dataclass(slots=True, frozen=True)
class RepositoryMetadata:
    """Provider-neutral repository metadata."""

    private: bool
    default_branch: str
    html_url: str


def repository_path(ref: RepositoryRef) -> str:
    """Return the quoted owner/repository API path segments."""
    return f"{quote(ref.owner, safe='')}/{quote(ref.repository, safe='')}"


class ProviderClient:
    """Provider-neutral authenticated REST client."""

    def __init__(self, session: ClientSession, credential: Credential) -> None:
        """Initialize a provider client."""
        self.session = session
        self.credential = credential
        if credential.provider == PROVIDER_GITHUB:
            self.api_base = "https://api.github.com"
            self._auth_origin = "https://api.github.com"
        elif credential.provider == PROVIDER_FORGEJO:
            self.api_base = f"{credential.base_url}/api/v1"
            parsed = urlsplit(credential.base_url)
            self._auth_origin = f"{parsed.scheme}://{parsed.netloc}"
        else:
            msg = f"Unsupported provider {credential.provider}"
            raise ValueError(msg)

    def _headers(self, url: str, *, binary: bool = False) -> dict[str, str]:
        """Return headers, attaching auth only to the trusted origin."""
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        headers = {"Accept": "application/octet-stream" if binary else "application/json"}
        if origin == self._auth_origin:
            scheme = "Bearer" if self.credential.provider == PROVIDER_GITHUB else "token"
            headers["Authorization"] = f"{scheme} {self.credential.token}"
        if self.credential.provider == PROVIDER_GITHUB:
            headers["X-GitHub-Api-Version"] = "2022-11-28"
        return headers

    async def _response(
        self,
        url: str,
        *,
        binary: bool = False,
        accepted: frozenset[int] = frozenset({200}),
    ) -> ClientResponse:
        """Open a response with bounded retry and redirect handling."""
        current = url
        for attempt in range(3):
            try:
                for _redirect in range(6):
                    response = await self.session.get(
                        current,
                        headers=self._headers(current, binary=binary),
                        allow_redirects=False,
                        timeout=ClientTimeout(total=300 if binary else 30),
                    )
                    if response.status in {301, 302, 303, 307, 308}:
                        location = response.headers.get("Location")
                        response.release()
                        if not location:
                            raise DownloadError("Provider returned a redirect without Location")
                        target = urljoin(str(response.url), location)
                        if urlsplit(target).scheme.lower() != "https":
                            raise DownloadError("Provider redirected to a non-HTTPS URL")
                        current = target
                        continue
                    if response.status in accepted:
                        return response
                    if response.status in {401, 403}:
                        response.release()
                        raise AuthenticationError("Provider rejected the configured token")
                    if response.status in RETRY_STATUSES:
                        delay = self._retry_delay(response, attempt)
                        response.release()
                        if attempt == 2:
                            raise DownloadError(f"Provider returned HTTP {response.status}")
                        await asyncio.sleep(delay)
                        break
                    if response.status == 404:
                        response.release()
                        raise RepositoryNotFoundError("Provider resource was not found")
                    status = response.status
                    response.release()
                    raise DownloadError(f"Provider returned HTTP {status}")
                else:
                    raise DownloadError("Provider exceeded five redirects")
            except (AuthenticationError, RepositoryNotFoundError, DownloadError):
                raise
            except (ClientError, TimeoutError) as err:
                if attempt == 2:
                    raise DownloadError("Provider request failed") from err
                await asyncio.sleep(2**attempt)
        raise DownloadError("Provider request failed")

    @staticmethod
    def _retry_delay(response: ClientResponse, attempt: int) -> float:
        """Parse Retry-After with a 60-second cap."""
        value = response.headers.get("Retry-After")
        if value:
            try:
                return min(60.0, max(0.0, float(value)))
            except ValueError:
                try:
                    seconds = (parsedate_to_datetime(value) - parsedate_to_datetime(
                        response.headers["Date"]
                    )).total_seconds()
                    return min(60.0, max(0.0, seconds))
                except (KeyError, TypeError, ValueError):
                    pass
        return float(2**attempt)

    async def _json(self, url: str) -> dict[str, Any]:
        """Read a JSON object."""
        response = await self._response(url)
        try:
            payload = await response.json()
        except (ClientError, json.JSONDecodeError) as err:
            raise DownloadError("Provider returned invalid JSON") from err
        finally:
            response.release()
        if not isinstance(payload, dict):
            raise DownloadError("Provider returned an unexpected JSON shape")
        return payload

    async def validate(self) -> None:
        """Validate provider type and token."""
        if self.credential.provider == PROVIDER_FORGEJO:
            await self._json(f"{self.api_base}/version")
        await self._json(f"{self.api_base}/user")

    async def repository(self, ref: RepositoryRef) -> RepositoryMetadata:
        """Fetch repository metadata."""
        payload = await self._json(f"{self.api_base}/repos/{repository_path(ref)}")
        return RepositoryMetadata(
            private=bool(payload.get("private", True)),
            default_branch=str(payload.get("default_branch") or ""),
            html_url=str(payload.get("html_url") or ref.repository_url),
        )

    async def resolve_version(self, ref: RepositoryRef, channel: str) -> ResolvedVersion:
        """Resolve latest stable release or exact main/master head."""
        if channel == "release":
            try:
                release = await self._json(f"{self.api_base}/repos/{repository_path(ref)}/releases/latest")
            except RepositoryNotFoundError as err:
                raise ReleaseNotFoundError("Repository has no stable release") from err
            if bool(release.get("draft")) or bool(release.get("prerelease")):
                raise ReleaseNotFoundError("Provider latest release is not stable")
            tag = str(release.get("tag_name") or "")
            if not tag:
                raise ReleaseNotFoundError("Stable release has no tag")
            assets = tuple(asset for asset in release.get("assets", []) if isinstance(asset, dict))
            return ResolvedVersion(
                ref=tag,
                display_version=tag,
                full_sha=None,
                release_url=str(release.get("html_url") or "") or None,
                release_notes=str(release.get("body") or "") or None,
                assets=assets,
            )

        try:
            branch = await self._json(f"{self.api_base}/repos/{repository_path(ref)}/branches/{quote(channel, safe='')}")
        except RepositoryNotFoundError as err:
            raise BranchNotFoundError(f"Branch {channel} does not exist") from err
        commit = branch.get("commit")
        if not isinstance(commit, dict):
            raise DownloadError("Provider branch response has no commit")
        sha = str(commit.get("sha") or commit.get("id") or "")
        if not sha:
            raise DownloadError("Provider branch response has no commit SHA")
        commit_url = str(commit.get("html_url") or commit.get("url") or "") or None
        message = commit.get("commit", {}).get("message") if isinstance(commit.get("commit"), dict) else None
        message = message or commit.get("message")
        return ResolvedVersion(
            ref=channel,
            display_version=sha[:12],
            full_sha=sha,
            release_url=commit_url,
            release_notes=str(message) if message else None,
        )

    async def get_file(self, ref: RepositoryRef, path: str, version_ref: str) -> bytes | None:
        """Fetch one repository file, returning None when absent."""
        endpoint = f"{self.api_base}/repos/{repository_path(ref)}/contents/{quote(path, safe='/')}?ref={quote(version_ref, safe='')}"
        try:
            payload = await self._json(endpoint)
        except RepositoryNotFoundError:
            return None
        encoded = payload.get("content")
        if not isinstance(encoded, str):
            return None
        try:
            return base64.b64decode(encoded, validate=False)
        except ValueError as err:
            raise DownloadError("Provider returned invalid base64 file content") from err

    async def download_source(self, ref: RepositoryRef, version_ref: str) -> bytes:
        """Download a source ZIP for a tag or branch."""
        encoded_ref = quote(version_ref, safe="")
        if self.credential.provider == PROVIDER_GITHUB:
            url = f"{self.api_base}/repos/{repository_path(ref)}/zipball/{encoded_ref}"
        else:
            url = f"{self.api_base}/repos/{repository_path(ref)}/archive/{encoded_ref}.zip"
        return await self.download(url)

    async def download_asset(self, asset: dict[str, Any]) -> bytes:
        """Download a provider release asset."""
        if self.credential.provider == PROVIDER_GITHUB:
            url = str(asset.get("url") or "")
        else:
            url = str(asset.get("browser_download_url") or "")
        if not url:
            raise DownloadError("Release asset has no download URL")
        return await self.download(url)

    async def download(self, url: str) -> bytes:
        """Stream a bounded binary response."""
        response = await self._response(url, binary=True)
        content = bytearray()
        try:
            async for chunk in response.content.iter_chunked(64 * 1024):
                content.extend(chunk)
                if len(content) > MAX_DOWNLOAD_BYTES:
                    raise SizeLimitError("Download exceeds 100 MiB")
        finally:
            response.release()
        return bytes(content)


def create_provider(session: ClientSession, credential: Credential) -> ProviderClient:
    """Create the client for a credential."""
    return ProviderClient(session, credential)
