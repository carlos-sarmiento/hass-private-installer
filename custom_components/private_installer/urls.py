"""Provider and repository URL validation."""

from __future__ import annotations

import re
from dataclasses import replace
from urllib.parse import unquote, urlsplit, urlunsplit

from .const import PROVIDER_FORGEJO, PROVIDER_GITHUB
from .exceptions import InvalidURLError
from .models import Credential, RepositoryRef

# GitHub and Forgejo owner and repository names are ASCII letters, digits, ".",
# "_" and "-". Anything else is rejected before it can reach an API path.
_NAME_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,100}")


def is_valid_repository_name(value: str) -> bool:
    """Return whether a decoded owner or repository name is safe to use."""
    return value not in {".", ".."} and _NAME_PATTERN.fullmatch(value) is not None


def normalize_base_url(provider: str, value: str) -> str:
    """Normalize and validate a provider base URL."""
    if provider == PROVIDER_GITHUB:
        return "https://github.com"
    if provider != PROVIDER_FORGEJO:
        raise InvalidURLError("Unsupported provider")

    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidURLError("Forgejo base URL must be a verified HTTPS URL")
    try:
        host = parsed.hostname.encode("idna").decode().lower()
    except UnicodeError as err:
        raise InvalidURLError("Invalid Forgejo hostname") from err
    if parsed.port:
        host = f"{host}:{parsed.port}"
    path = parsed.path.rstrip("/")
    return urlunsplit(("https", host, path, "", ""))


def normalize_repository_path(value: str | None) -> str:
    """Validate a repository-relative POSIX path."""
    if not value:
        return ""
    decoded = unquote(value.strip())
    if "\0" in decoded or "\\" in decoded or decoded.startswith("/"):
        raise InvalidURLError("Repository path must be relative")
    parts = decoded.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise InvalidURLError("Repository path contains an unsafe segment")
    return "/".join(parts)


def parse_repository_url(value: str, credentials: list[Credential]) -> tuple[RepositoryRef, Credential]:
    """Resolve a canonical repository URL against configured credentials."""
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidURLError("Repository URL must be canonical HTTPS")

    host = parsed.hostname.encode("idna").decode().lower()
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    origin = urlunsplit(("https", netloc, "", "", ""))

    unsafe_name = False
    for credential in credentials:
        base = urlsplit(credential.base_url)
        base_origin = urlunsplit((base.scheme, base.netloc, "", "", ""))
        if origin != base_origin:
            continue
        prefix = base.path.rstrip("/")
        path = parsed.path.rstrip("/")
        if prefix and not path.startswith(f"{prefix}/"):
            continue
        relative = path[len(prefix) :].strip("/") if prefix else path.strip("/")
        parts = [unquote(part) for part in relative.split("/")]
        if len(parts) != 2 or any(part in {"", ".", ".."} for part in parts):
            continue
        owner, repository = parts
        if repository.endswith(".git"):
            repository = repository[:-4]
        if not is_valid_repository_name(owner) or not is_valid_repository_name(repository):
            unsafe_name = True
            continue
        canonical = f"{credential.base_url}/{owner}/{repository}"
        ref = RepositoryRef(
            provider=credential.provider,
            base_url=credential.base_url,
            owner=owner,
            repository=repository,
            repository_url=canonical,
        )
        return ref, replace(credential)

    if unsafe_name:
        raise InvalidURLError("Repository owner or name contains unsupported characters")
    raise InvalidURLError("Repository URL does not match a configured domain")
