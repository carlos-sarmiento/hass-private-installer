"""Private Installer exceptions."""


class PrivateInstallerError(Exception):
    """Base error with a stable public code."""

    code = "unknown_error"


class InvalidURLError(PrivateInstallerError):
    """Repository or base URL is invalid."""

    code = "invalid_url"


class DomainNotConfiguredError(PrivateInstallerError):
    """No credential exists for a repository host."""

    code = "domain_not_configured"


class AuthenticationError(PrivateInstallerError):
    """Provider rejected credentials."""

    code = "authentication_failed"


class RepositoryNotFoundError(PrivateInstallerError):
    """Repository does not exist or is inaccessible."""

    code = "repository_not_found"


class ReleaseNotFoundError(PrivateInstallerError):
    """Repository has no stable release."""

    code = "release_not_found"


class BranchNotFoundError(PrivateInstallerError):
    """Requested branch does not exist."""

    code = "branch_not_found"


class InvalidManifestError(PrivateInstallerError):
    """hacs.json or manifest.json is invalid."""

    code = "invalid_manifest"


class InvalidLayoutError(PrivateInstallerError):
    """Repository does not match the selected package type."""

    code = "invalid_layout"


class UnsafeArchiveError(PrivateInstallerError):
    """Archive contains an unsafe entry."""

    code = "unsafe_archive"


class SizeLimitError(PrivateInstallerError):
    """Download or archive exceeds a configured bound."""

    code = "size_limit_exceeded"


class TargetCollisionError(PrivateInstallerError):
    """Install target is not owned by this package."""

    code = "target_collision"


class ChannelMismatchError(PrivateInstallerError):
    """An installed package uses another channel."""

    code = "channel_mismatch"


class PackageNotFoundError(PrivateInstallerError):
    """Package ID is unknown."""

    code = "package_not_found"


class RemovalNotConfirmedError(PrivateInstallerError):
    """Package removal was not explicitly confirmed."""

    code = "removal_not_confirmed"


class SelfRemovalError(PrivateInstallerError):
    """Private Installer cannot remove its own integration package."""

    code = "self_removal_forbidden"


class OperationInProgressError(PrivateInstallerError):
    """A filesystem mutation is already running."""

    code = "operation_in_progress"


class DownloadError(PrivateInstallerError):
    """Provider content could not be downloaded."""

    code = "download_failed"


class StorageError(PrivateInstallerError):
    """Package state could not be committed."""

    code = "storage_failed"


class RequirementsError(PrivateInstallerError):
    """Integration Python requirements could not be prepared for offline use."""

    code = "requirements_failed"


class ResourceRegistrationError(PrivateInstallerError):
    """Lovelace resource operation failed."""

    code = "resource_registration_failed"
