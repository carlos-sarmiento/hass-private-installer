"""URL contract tests."""

import pytest

from custom_components.private_installer.exceptions import InvalidURLError
from custom_components.private_installer.models import Credential
from custom_components.private_installer.urls import (
    normalize_base_url,
    normalize_repository_path,
    parse_repository_url,
)

GIT_BASE = "https://git.example/git"


def credential(base_url: str = "https://forge.example/forge") -> Credential:
    return Credential(
        subentry_id="one",
        provider="forgejo",
        base_url=base_url,
        token="redacted",
    )


def test_normalize_forgejo_base_with_prefix_and_port() -> None:
    assert (
        normalize_base_url("forgejo", "https://Forge.Example:8443/forge/")
        == "https://forge.example:8443/forge"
    )


@pytest.mark.parametrize(
    "value",
    (
        "http://forge.example",
        "https://user@forge.example",
        "https://forge.example?token=nope",
        "https://forge.example/#fragment",
    ),
)
def test_reject_unsafe_forgejo_base(value: str) -> None:
    with pytest.raises(InvalidURLError):
        normalize_base_url("forgejo", value)


def test_parse_repository_under_forgejo_prefix() -> None:
    ref, selected = parse_repository_url(
        "https://forge.example/forge/Owner/thing.git/", [credential()]
    )
    assert ref.full_name == "Owner/thing"
    assert ref.repository_url == "https://forge.example/forge/Owner/thing"
    assert selected.token == "redacted"


def test_parse_github_requires_github_credential() -> None:
    github = Credential(
        subentry_id="github",
        provider="github",
        base_url="https://github.com",
        token="redacted",
    )
    ref, _ = parse_repository_url("https://github.com/owner/repository", [github])
    assert ref.provider == "github"
    assert ref.full_name == "owner/repository"


@pytest.mark.parametrize(
    "url",
    (
        "https://git.example/git/own%2Fer/thing",
        "https://git.example/git/owner/th%3Fing",
        "https://git.example/git/owner/th%23ing",
        "https://git.example/git/ow%20ner/thing",
        "https://git.example/git/owner/th%00ing",
        "https://git.example/git/own%C3%A9r/thing",
        "https://git.example/git/owner/.git",
    ),
)
def test_reject_unsafe_owner_or_repository(url: str) -> None:
    with pytest.raises(InvalidURLError, match="unsupported characters"):
        parse_repository_url(url, [credential(GIT_BASE)])


def test_accept_dotted_underscored_names() -> None:
    ref, _ = parse_repository_url(
        "https://git.example/git/my.org_1/hass-thing.v2", [credential(GIT_BASE)]
    )
    assert ref.full_name == "my.org_1/hass-thing.v2"


@pytest.mark.parametrize("path", ("/absolute", "../escape", "a//b", "a\\b", "a/%2e%2e/b"))
def test_reject_unsafe_repository_path(path: str) -> None:
    with pytest.raises(InvalidURLError):
        normalize_repository_path(path)
