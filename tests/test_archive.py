"""Archive extraction safety tests."""

import stat
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from custom_components.private_installer.archive import extract_zip
from custom_components.private_installer.exceptions import UnsafeArchiveError


def make_zip(entries: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "target")
    return output.getvalue()


def test_extract_strips_one_generated_repository_root(tmp_path: Path) -> None:
    content = make_zip(
        {
            "owner-repo-sha/custom_components/demo/manifest.json": b"{}",
            "owner-repo-sha/custom_components/demo/__init__.py": b"",
        }
    )
    extract_zip(content, tmp_path, strip_common_root=True)
    assert (tmp_path / "custom_components/demo/manifest.json").is_file()


@pytest.mark.parametrize("name", ("../escape", "/absolute", "root/../../escape", "root\\file"))
def test_rejects_traversal_and_non_posix_paths(tmp_path: Path, name: str) -> None:
    with pytest.raises(UnsafeArchiveError):
        extract_zip(make_zip({name: b"bad"}), tmp_path, strip_common_root=False)


def test_rejects_symlinks(tmp_path: Path) -> None:
    with pytest.raises(UnsafeArchiveError):
        extract_zip(make_zip({}, symlink="link"), tmp_path, strip_common_root=False)


def test_rejects_casefold_collisions(tmp_path: Path) -> None:
    with pytest.raises(UnsafeArchiveError):
        extract_zip(make_zip({"File.js": b"one", "file.js": b"two"}), tmp_path, strip_common_root=False)
