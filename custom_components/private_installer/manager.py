"""Private Installer package lifecycle manager."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import stat
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import quote

from awesomeversion import AwesomeVersion
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .archive import extract_zip
from .const import (
    CHANNEL_RELEASE,
    DOMAIN,
    EVENT_CHANGED,
    EVENT_PROGRESS,
    PACKAGE_INTEGRATION,
    PACKAGE_PLUGIN,
    PLUGIN_DIRECTORY,
    PLUGIN_URL_PREFIX,
    REQUIREMENTS_DIRECTORY,
    REQUIREMENTS_ISSUE_PREFIX,
    RESTART_ISSUE_ID,
    SUBENTRY_TYPE_CREDENTIAL,
    UPDATE_INTERVAL,
)
from .exceptions import (
    AuthenticationError,
    ChannelMismatchError,
    InvalidManifestError,
    PackageNotFoundError,
    PrivateInstallerError,
    ReleaseNotFoundError,
    RemovalNotConfirmedError,
    RequirementsError,
    SelfRemovalError,
    StorageError,
    TargetCollisionError,
)
from .frontend import FrontendManager
from .models import (
    Credential,
    OperationResult,
    PackageRecord,
    RepositoryRef,
    ResolvedVersion,
    make_package_id,
    utcnow_iso,
)
from .package_manifest import (
    DOMAIN_PATTERN,
    HacsManifest,
    ResolvedPackage,
    plugin_candidates,
    resolve_integration,
    resolve_plugin,
    validate_manifest_rules,
)
from .providers import ProviderClient, RepositoryMetadata, create_provider
from .requirements import (
    RequirementsLock,
    manifest_requirements,
    materialize,
    prune,
    read_lock,
    rewrite_manifest,
    run_command,
    write_lock,
)
from .store import PackageStore
from .transaction import DirectoryTransaction, acknowledge_recovery, recover_transactions
from .urls import normalize_repository_path, parse_repository_url

LOGGER = logging.getLogger(__name__)
Listener = Callable[[str, str], None]


class PrivateInstallerManager:
    """Coordinate credentials, providers, files, records, and entities."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the manager."""
        self.hass = hass
        self.entry = entry
        self.store = PackageStore(hass)
        self.session = async_get_clientsession(hass)
        self.config_directory = Path(hass.config.config_dir)
        self.component_directory = self.config_directory / "custom_components"
        self.plugin_directory = self.config_directory / PLUGIN_DIRECTORY
        self.state_directory = self.config_directory / ".storage" / DOMAIN
        self.work_directory = self.state_directory / "work"
        self.journal_directory = self.state_directory / "operations"
        self.requirements_directory = self.state_directory / REQUIREMENTS_DIRECTORY
        self.requirements_runner = run_command
        self.frontend = FrontendManager(hass, self.plugin_directory)
        self.credentials: dict[str, Credential] = {}
        self._listeners: set[Listener] = set()
        self._mutation_lock = asyncio.Lock()
        self._unsub_interval: Callable[[], None] | None = None
        self.process_marker = hass.data.setdefault(f"{DOMAIN}_process_marker", uuid.uuid4().hex)

    @property
    def packages(self) -> dict[str, PackageRecord]:
        """Return live package records."""
        return self.store.packages

    async def async_setup(self) -> None:
        """Load, recover, register frontend, and start refresh polling."""
        self.component_directory.mkdir(parents=True, exist_ok=True)
        self.plugin_directory.mkdir(parents=True, exist_ok=True)
        self.state_directory.mkdir(parents=True, exist_ok=True)
        await self.store.async_load()
        restored = await self.hass.async_add_executor_job(
            recover_transactions,
            self.journal_directory,
            (self.component_directory, self.plugin_directory),
            True,
        )
        for metadata in restored:
            package_id = metadata.get("package_id")
            previous = metadata.get("previous_record")
            if "previous_restart_required" in metadata:
                self.store.restart_required = metadata["previous_restart_required"]
            if not isinstance(package_id, str):
                continue
            if isinstance(previous, dict):
                self.store.packages[package_id] = PackageRecord.from_dict(previous)
            else:
                self.store.packages.pop(package_id, None)

        self._clear_restart_state_after_restart()
        self._load_credentials()
        self._reconcile_credentials()
        await self.store.async_save(self.process_marker)
        await self.hass.async_add_executor_job(acknowledge_recovery, self.journal_directory)
        await self.frontend.async_setup()
        self._unsub_interval = async_track_time_interval(
            self.hass, self._scheduled_refresh, UPDATE_INTERVAL
        )
        # The initial refresh also prepares offline requirements for packages
        # installed before this feature existed.
        self.hass.async_create_task(self.async_refresh(), "Private Installer initial refresh")

    async def async_unload(self) -> None:
        """Stop polling and remove the panel."""
        if self._unsub_interval:
            self._unsub_interval()
            self._unsub_interval = None
        await self.frontend.async_unload()

    async def _scheduled_refresh(self, _now: Any) -> None:
        await self.async_refresh()

    def _load_credentials(self) -> None:
        self.credentials = {}
        for subentry in self.entry.get_subentries_of_type(SUBENTRY_TYPE_CREDENTIAL):
            data = subentry.data
            credential = Credential(
                subentry_id=subentry.subentry_id,
                provider=str(data["provider"]),
                base_url=str(data["base_url"]),
                token=str(data["token"]),
            )
            self.credentials[credential.base_url] = credential

    def _reconcile_credentials(self) -> None:
        for record in self.store.packages.values():
            credential = self.credentials.get(record.base_url)
            record.credential_subentry_id = credential.subentry_id if credential else None
            if credential is None:
                record.available = False
                record.status = "credential_missing"
                record.last_error = "Credential domain is not configured"
                self._create_credential_issue(record.base_url)
            elif record.status == "credential_missing":
                record.available = True
                record.status = "ready"
                record.last_error = None
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(record.base_url))

    async def async_credentials_changed(self) -> None:
        """Reload credential subentries and update package availability."""
        self._load_credentials()
        self._reconcile_credentials()
        await self.store.async_save(self.process_marker)
        self._notify("credentials", "")

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Subscribe to package changes."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def _notify(self, action: str, package_id: str) -> None:
        self.hass.bus.async_fire(EVENT_CHANGED, {"action": action, "package_id": package_id})
        for listener in tuple(self._listeners):
            listener(action, package_id)

    def _progress(
        self,
        operation_id: str,
        package_id: str,
        operation: str,
        phase: str,
        progress: int,
        message: str,
    ) -> None:
        self.hass.bus.async_fire(
            EVENT_PROGRESS,
            {
                "operation_id": operation_id,
                "package_id": package_id,
                "operation": operation,
                "phase": phase,
                "progress": progress,
                "message": message,
            },
        )

    async def async_install(
        self,
        repository_url: str,
        package_type: str,
        channel: str,
        repository_path: str = "",
    ) -> OperationResult:
        """Install a new package or return its idempotent current result."""
        return await self._async_install(
            repository_url,
            package_type,
            channel,
            repository_path,
            is_update=False,
        )

    async def async_update(self, package_id: str) -> OperationResult:
        """Install the provider's current identifier for an existing package."""
        record = self.store.packages.get(package_id)
        if record is None:
            raise PackageNotFoundError(package_id)
        return await self._async_install(
            record.repository_url,
            record.package_type,
            record.channel,
            record.repository_path,
            is_update=True,
        )

    async def async_change_channel(self, package_id: str, channel: str) -> OperationResult:
        """Reinstall an existing package in place from another channel."""
        record = self.store.packages.get(package_id)
        if record is None:
            raise PackageNotFoundError(package_id)
        return await self._async_install(
            record.repository_url,
            record.package_type,
            channel,
            record.repository_path,
            is_update=True,
        )

    def _journal_pending(self) -> bool:
        """Return whether an interrupted transaction journal awaits recovery."""
        return any(self.journal_directory.glob("*.json"))

    async def _async_journal_pending(self) -> bool:
        """Check the transaction journal without blocking the event loop."""
        return await self.hass.async_add_executor_job(self._journal_pending)

    @staticmethod
    async def _await_io(work: Awaitable[Any]) -> Any:
        """Do not race executor/storage work against cancellation rollback."""
        future = asyncio.ensure_future(work)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # Executor jobs cannot be cancelled once running. Join before undoing.
            await future
            raise

    async def async_adopt(
        self,
        repository_url: str,
        package_type: str,
        channel: str = "release",
        repository_path: str = "",
        *,
        expected_domain: str,
        confirm: bool,
        actor_id: str | None = None,
    ) -> OperationResult:
        """Explicitly replace an unowned integration, retaining its original tree."""
        if confirm is not True:
            raise InvalidManifestError("Adoption requires explicit confirmation")
        if package_type != PACKAGE_INTEGRATION:
            raise InvalidManifestError("Only integration adoption is supported")
        if not DOMAIN_PATTERN.fullmatch(expected_domain) or expected_domain == DOMAIN:
            raise InvalidManifestError("Invalid adoption domain")
        if any(
            path.is_symlink()
            for path in (
                self.component_directory,
                self.component_directory / expected_domain,
                self.state_directory.parent,
                self.state_directory,
                self.work_directory,
                self.journal_directory,
                self.state_directory / "adoptions",
            )
        ):
            raise InvalidManifestError("Adoption rejects symlinked package or state paths")
        return await self._async_install(
            repository_url,
            package_type,
            channel,
            repository_path,
            is_update=False,
            adoption_domain=expected_domain,
            actor_id=actor_id,
        )

    async def _async_install(
        self,
        repository_url: str,
        package_type: str,
        channel: str,
        repository_path: str,
        *,
        is_update: bool,
        adoption_domain: str | None = None,
        actor_id: str | None = None,
    ) -> OperationResult:
        repository_path = normalize_repository_path(repository_path)
        ref, credential = parse_repository_url(repository_url, list(self.credentials.values()))
        package_id = make_package_id(
            ref.provider, ref.base_url, ref.full_name, package_type, repository_path
        )
        existing = self.store.packages.get(package_id)
        if adoption_domain and existing:
            raise TargetCollisionError("Package already managed; use update")
        if existing and existing.channel != channel and not is_update:
            raise ChannelMismatchError("Remove the package before changing its channel")
        if existing and not is_update:
            return self._result(uuid.uuid4().hex, existing, changed=False)

        operation = (
            "change_channel"
            if existing and existing.channel != channel
            else "update"
            if existing
            else "install"
        )
        operation_id = uuid.uuid4().hex
        async with self._mutation_lock:
            if await self._async_journal_pending():
                raise StorageError(
                    "Pending transaction recovery; reload Private Installer before another mutation"
                )
            existing = self.store.packages.get(package_id)
            if adoption_domain and existing:
                raise TargetCollisionError("Package already managed; use update")
            if adoption_domain:
                operation = "adopt"
            self._progress(operation_id, package_id, operation, "queued", 0, "Operation queued")
            provider = create_provider(self.session, credential)
            working = self.work_directory / operation_id
            with suppress(OSError):
                await self.hass.async_add_executor_job(shutil.rmtree, working)
            working.mkdir(parents=True, exist_ok=True)
            try:
                self._progress(
                    operation_id, package_id, operation, "resolving", 10, "Resolving repository"
                )
                metadata = await provider.repository(ref)
                version = await provider.resolve_version(ref, channel)
                if (
                    existing
                    and existing.channel == channel
                    and self._version_matches(existing, version)
                    and self._target(existing).exists()
                ):
                    existing.latest_version = version.display_version
                    existing.latest_sha = version.full_sha
                    existing.last_checked = utcnow_iso()
                    existing.last_error = None
                    await self.store.async_save(self.process_marker)
                    return self._result(operation_id, existing, changed=False)

                manifest_path = f"{repository_path}/hacs.json" if repository_path else "hacs.json"
                hacs_content = await provider.get_file(
                    ref, manifest_path, version.full_sha or version.ref
                )
                manifest = HacsManifest.parse(hacs_content)
                validate_manifest_rules(manifest, package_type, channel)
                self._validate_home_assistant(manifest)

                self._progress(
                    operation_id, package_id, operation, "downloading", 30, "Downloading package"
                )
                resolved = await self._download_and_resolve(
                    provider,
                    ref,
                    metadata,
                    version,
                    manifest,
                    package_type,
                    repository_path,
                    working,
                )
                target = self._target_for(package_type, package_id, resolved)
                if adoption_domain:
                    await self.hass.async_add_executor_job(
                        self._validate_adoption, target, resolved, adoption_domain
                    )
                if (
                    not adoption_domain
                    and target.exists()
                    and (
                        (
                            existing is None
                            and not self._is_self_install_target(package_type, resolved, target)
                        )
                        or (
                            existing is not None
                            and Path(existing.target_path)
                            != target.relative_to(self.config_directory)
                        )
                    )
                ):
                    raise TargetCollisionError(f"Target already exists: {target}")

                self._progress(
                    operation_id, package_id, operation, "validating", 50, "Validating package"
                )
                staging = target.parent / f".{target.name}.{operation_id}.staging"
                await self.hass.async_add_executor_job(
                    self._prepare_staging, resolved.source, staging, target, manifest
                )
                previous_lock: RequirementsLock | None = None
                new_lock: RequirementsLock | None = None
                if package_type == PACKAGE_INTEGRATION:
                    self._progress(
                        operation_id,
                        package_id,
                        operation,
                        "requirements",
                        60,
                        "Preparing offline requirements",
                    )
                    previous_lock = await self.hass.async_add_executor_job(
                        read_lock, self.requirements_directory, package_id
                    )
                    try:
                        new_lock = await self.hass.async_add_executor_job(
                            self._stage_requirements, package_id, staging
                        )
                    except BaseException:
                        with suppress(OSError):
                            await self.hass.async_add_executor_job(shutil.rmtree, staging)
                        raise
                resource_url = None
                if package_type == PACKAGE_PLUGIN:
                    resource_url = (
                        f"{PLUGIN_URL_PREFIX}/{package_id}/{resolved.resource_filename}"
                        f"?version={quote(version.display_version, safe='')}"
                    )
                record = self._build_record(
                    package_id,
                    credential,
                    ref,
                    metadata,
                    version,
                    manifest,
                    resolved,
                    package_type,
                    channel,
                    repository_path,
                    target,
                    resource_url,
                    existing,
                )
                if adoption_domain:
                    record.adoption_archive = str(
                        (
                            self.state_directory / "adoptions" / operation_id / "original"
                        ).relative_to(self.config_directory)
                    )
                    record.adopted_by = actor_id
                    record.adopted_at = utcnow_iso()
                transaction = DirectoryTransaction(
                    operation_id,
                    target,
                    staging,
                    self.journal_directory,
                    {
                        "package_id": package_id,
                        "previous_record": existing.to_dict() if existing else None,
                        "previous_restart_required": self.store.restart_required,
                        "operation": operation,
                        "actor_id": actor_id,
                        "record": record.to_dict(),
                    },
                )
                if adoption_domain:
                    transaction.archive = self.config_directory / record.adoption_archive
                await self._await_io(self.hass.async_add_executor_job(transaction.begin))
                previous_restart_required = self.store.restart_required
                try:
                    self._progress(
                        operation_id, package_id, operation, "installing", 70, "Installing files"
                    )
                    if adoption_domain:

                        def swap_adoption() -> None:
                            self._validate_adoption(target, resolved, adoption_domain)
                            transaction.swap()

                        await self._await_io(self.hass.async_add_executor_job(swap_adoption))
                    else:
                        await self._await_io(self.hass.async_add_executor_job(transaction.swap))
                    if package_type == PACKAGE_INTEGRATION:
                        await self._await_io(
                            self.hass.async_add_executor_job(
                                write_lock, self.requirements_directory, package_id, new_lock
                            )
                        )
                    self._progress(
                        operation_id,
                        package_id,
                        operation,
                        "registering",
                        90,
                        "Registering package",
                    )
                    if package_type == PACKAGE_PLUGIN and resource_url:
                        await self.frontend.async_set_resource(package_id, resource_url)
                    self.store.packages[package_id] = record
                    if package_type == PACKAGE_INTEGRATION:
                        self.store.restart_required = True
                    await self._await_io(self.store.async_save(self.process_marker))
                    await self._await_io(self.hass.async_add_executor_job(transaction.commit))
                except BaseException:
                    if transaction.committed:
                        raise
                    await self._await_io(
                        self.hass.async_add_executor_job(transaction.rollback, False)
                    )
                    if package_type == PACKAGE_INTEGRATION:
                        await self._await_io(
                            self.hass.async_add_executor_job(
                                write_lock, self.requirements_directory, package_id, previous_lock
                            )
                        )
                    if existing:
                        self.store.packages[package_id] = existing
                        if existing.package_type == PACKAGE_PLUGIN and existing.resource_url:
                            await self.frontend.async_set_resource(
                                package_id, existing.resource_url
                            )
                    else:
                        self.store.packages.pop(package_id, None)
                        if package_type == PACKAGE_PLUGIN:
                            await self.frontend.async_remove_resource(package_id)
                    self.store.restart_required = previous_restart_required
                    await self._await_io(self.store.async_save(self.process_marker))
                    await self._await_io(
                        self.hass.async_add_executor_job(transaction.finish_rollback)
                    )
                    raise

                if package_type == PACKAGE_INTEGRATION:
                    with suppress(OSError):
                        await self.hass.async_add_executor_job(
                            prune,
                            self.requirements_directory,
                            package_id,
                            new_lock.key if new_lock else None,
                        )
                    self._clear_requirements_issue(package_id)
                    self._create_restart_issue()

                self._progress(
                    operation_id, package_id, operation, "complete", 100, "Operation complete"
                )
                self._notify("updated" if existing else "added", package_id)
                return self._result(operation_id, record, changed=True, operation=operation)
            except PrivateInstallerError as err:
                self._progress(operation_id, package_id, operation, "failed", 0, str(err))
                raise
            except Exception as err:
                LOGGER.exception("Unexpected package operation failure package_id=%s", package_id)
                self._progress(operation_id, package_id, operation, "failed", 0, "Operation failed")
                raise StorageError("Package operation failed") from err
            finally:
                with suppress(OSError):
                    await self.hass.async_add_executor_job(shutil.rmtree, working)

    async def _download_and_resolve(
        self,
        provider: ProviderClient,
        ref: RepositoryRef,
        metadata: RepositoryMetadata,
        version: ResolvedVersion,
        manifest: HacsManifest,
        package_type: str,
        repository_path: str,
        working: Path,
    ) -> ResolvedPackage:
        del metadata
        if package_type == PACKAGE_INTEGRATION and manifest.zip_release and version.assets:
            asset = self._find_asset(version, manifest.filename or "")
            if asset is None:
                raise ReleaseNotFoundError(f"Release asset {manifest.filename!r} was not found")
            content = await provider.download_asset(asset)
            root = working / "release"
            await self.hass.async_add_executor_job(
                partial(extract_zip, content, root, strip_common_root=False)
            )
            resolved = await self.hass.async_add_executor_job(
                partial(resolve_integration, root, manifest, release_zip=True)
            )
            return replace(resolved, payload_sha256=hashlib.sha256(content).hexdigest())

        if package_type == PACKAGE_PLUGIN and version.assets:
            for filename in plugin_candidates(ref.repository, manifest):
                if asset := self._find_asset(version, filename):
                    content = await provider.download_asset(asset)
                    root = working / "plugin"
                    await self.hass.async_add_executor_job(
                        self._write_plugin_asset, root, filename, content
                    )
                    return ResolvedPackage(
                        source=root / filename,
                        display_name=manifest.name or ref.repository,
                        resource_filename=filename,
                        payload_sha256=hashlib.sha256(content).hexdigest(),
                    )

        content = await provider.download_source(ref, version.full_sha or version.ref)
        root = working / "repository"
        await self.hass.async_add_executor_job(
            partial(extract_zip, content, root, strip_common_root=True)
        )
        resolved = await self.hass.async_add_executor_job(
            self._resolve_source_package,
            root,
            repository_path,
            manifest,
            package_type,
            ref.repository,
        )
        return replace(resolved, payload_sha256=hashlib.sha256(content).hexdigest())

    @staticmethod
    def _write_plugin_asset(root: Path, filename: str, content: bytes) -> None:
        root.mkdir(parents=True, exist_ok=True)
        (root / filename).write_bytes(content)

    @staticmethod
    def _resolve_source_package(
        root: Path,
        repository_path: str,
        manifest: HacsManifest,
        package_type: str,
        repository: str,
    ) -> ResolvedPackage:
        package_root = root.joinpath(*repository_path.split("/")) if repository_path else root
        if not package_root.is_dir() or not package_root.resolve().is_relative_to(root.resolve()):
            raise InvalidManifestError("Repository path does not exist in selected version")
        if package_type == PACKAGE_INTEGRATION:
            return resolve_integration(package_root, manifest, release_zip=False)
        return resolve_plugin(package_root, repository, manifest)

    @staticmethod
    def _find_asset(version: ResolvedVersion, filename: str) -> dict[str, Any] | None:
        return next((asset for asset in version.assets if asset.get("name") == filename), None)

    def _validate_adoption(self, target: Path, resolved: ResolvedPackage, domain: str) -> None:
        if resolved.integration_domain != domain:
            raise InvalidManifestError("Repository domain does not match confirmed domain")
        if (
            any(
                path.is_symlink()
                for path in (
                    target.parent,
                    target,
                    self.state_directory.parent,
                    self.state_directory,
                    self.state_directory / "adoptions",
                )
            )
            or not target.is_dir()
        ):
            raise TargetCollisionError("Adoption requires a real existing integration directory")
        relative = str(target.relative_to(self.config_directory))
        if any(
            Path(record.target_path) == Path(relative) or record.integration_domain == domain
            for record in self.store.packages.values()
        ):
            raise TargetCollisionError("Integration target is already owned by another package")
        for path in (target, *target.rglob("*")):
            mode = path.lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise InvalidManifestError("Adoption rejects symlinks and special files")
        try:
            old = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as err:
            raise InvalidManifestError("Existing manifest.json is invalid") from err
        if (
            not isinstance(old, dict)
            or old.get("domain") != domain
            or any(not isinstance(old.get(key), str) or not old[key] for key in ("name", "version"))
        ):
            raise InvalidManifestError("Existing manifest does not match confirmed integration")

    @staticmethod
    def _prepare_staging(
        source: Path,
        staging: Path,
        target: Path,
        manifest: HacsManifest,
    ) -> None:
        if staging.exists():
            shutil.rmtree(staging)
        if source.is_dir():
            shutil.copytree(source, staging)
        else:
            staging.mkdir(parents=True)
            shutil.copy2(source, staging / source.name)
        persistent = manifest.persistent_directory
        if persistent and target.is_dir() and (target / persistent).exists():
            for path in (target / persistent, *(target / persistent).rglob("*")):
                if path.is_symlink():
                    raise InvalidManifestError("Persistent data contains a symlink")
            destination = staging / persistent
            if destination.exists():
                shutil.rmtree(destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(target / persistent, destination)

    def _stage_requirements(self, package_id: str, staging: Path) -> RequirementsLock | None:
        """Materialize staged manifest requirements and point the manifest at them."""
        manifest_path = staging / "manifest.json"
        lock = materialize(
            self.requirements_directory,
            package_id,
            manifest_requirements(manifest_path),
            utcnow_iso(),
            self.requirements_runner,
        )
        rewrite_manifest(manifest_path, lock, package_id)
        return lock

    def _reconcile_package_requirements(self, record: PackageRecord) -> bool:
        """Bring one installed integration's offline requirements up to date.

        Covers integrations installed before offline requirements existed, and
        a lock that was lost. Returns whether anything changed on disk.
        """
        manifest_path = self._target(record) / "manifest.json"
        if not manifest_path.is_file():
            return False
        # Always the declared requirements, never the rewritten pins, so a lost
        # lock is rebuilt from the original source rather than from an index.
        requirements = manifest_requirements(manifest_path)
        current = read_lock(self.requirements_directory, record.package_id)
        lock = materialize(
            self.requirements_directory,
            record.package_id,
            requirements,
            utcnow_iso(),
            self.requirements_runner,
        )
        if lock is None and current is None:
            return rewrite_manifest(manifest_path, None)
        changed = rewrite_manifest(manifest_path, lock, record.package_id)
        write_lock(self.requirements_directory, record.package_id, lock)
        prune(self.requirements_directory, record.package_id, lock.key if lock else None)
        return changed or lock != current

    async def async_reconcile_requirements(self) -> None:
        """Prepare offline requirements for every managed integration.

        Runs at startup and on every refresh. Failures leave installed files
        untouched, raise a repair issue, and retry on the next refresh.
        """
        async with self._mutation_lock:
            if await self._async_journal_pending():
                return
            for record in list(self.store.packages.values()):
                if record.package_type != PACKAGE_INTEGRATION or record.integration_domain == DOMAIN:
                    continue
                try:
                    changed = await self.hass.async_add_executor_job(
                        self._reconcile_package_requirements, record
                    )
                except RequirementsError as err:
                    LOGGER.warning(
                        "Offline requirements for %s are not ready: %s", record.display_name, err
                    )
                    self._create_requirements_issue(record, str(err))
                    continue
                except Exception:
                    LOGGER.exception(
                        "Unexpected offline requirements failure package_id=%s", record.package_id
                    )
                    self._create_requirements_issue(record, "Unexpected failure; see the log")
                    continue
                self._clear_requirements_issue(record.package_id)
                if changed:
                    LOGGER.info(
                        "Prepared offline requirements for %s; they apply from the next start",
                        record.display_name,
                    )

    def _build_record(
        self,
        package_id: str,
        credential: Credential,
        ref: RepositoryRef,
        metadata: RepositoryMetadata,
        version: ResolvedVersion,
        manifest: HacsManifest,
        resolved: ResolvedPackage,
        package_type: str,
        channel: str,
        repository_path: str,
        target: Path,
        resource_url: str | None,
        existing: PackageRecord | None,
    ) -> PackageRecord:
        now = utcnow_iso()
        return PackageRecord(
            package_id=package_id,
            provider=ref.provider,
            base_url=ref.base_url,
            credential_subentry_id=credential.subentry_id,
            owner=ref.owner,
            repository=ref.repository,
            repository_url=ref.repository_url,
            repository_path=repository_path,
            package_type=package_type,
            channel=channel,
            display_name=resolved.display_name,
            target_path=str(target.relative_to(self.config_directory)),
            installed_version=version.display_version,
            latest_version=version.display_version,
            installed_sha=version.full_sha,
            latest_sha=version.full_sha,
            payload_sha256=resolved.payload_sha256,
            integration_domain=resolved.integration_domain,
            resource_filename=resolved.resource_filename,
            resource_url=resource_url,
            release_url=version.release_url,
            release_notes=version.release_notes,
            repository_private=metadata.private,
            persistent_directory=manifest.persistent_directory,
            available=True,
            status="restart_required" if package_type == PACKAGE_INTEGRATION else "ready",
            restart_required=package_type == PACKAGE_INTEGRATION,
            last_checked=now,
            last_error=None,
            installed_at=existing.installed_at if existing else now,
            updated_at=now,
            adoption_archive=existing.adoption_archive if existing else None,
            adopted_by=existing.adopted_by if existing else None,
            adopted_at=existing.adopted_at if existing else None,
        )

    async def async_refresh(self, package_id: str | None = None) -> dict[str, int]:
        """Refresh one or every package without changing installed files."""
        records = (
            [self.store.packages[package_id]]
            if package_id and package_id in self.store.packages
            else list(self.store.packages.values())
            if package_id is None
            else []
        )
        if package_id and not records:
            raise PackageNotFoundError(package_id)
        refreshed = 0
        failed = 0
        for record in records:
            credential = self.credentials.get(record.base_url)
            if credential is None:
                record.available = False
                record.status = "credential_missing"
                record.last_error = "Credential domain is not configured"
                failed += 1
                continue
            ref = RepositoryRef(
                provider=record.provider,
                base_url=record.base_url,
                owner=record.owner,
                repository=record.repository,
                repository_url=record.repository_url,
            )
            try:
                version = await create_provider(self.session, credential).resolve_version(
                    ref, record.channel
                )
                record.latest_version = version.display_version
                record.latest_sha = version.full_sha
                record.release_url = version.release_url
                record.release_notes = version.release_notes
                record.available = True
                if record.status not in {"restart_required"}:
                    record.status = "ready"
                record.last_error = None
                record.last_checked = utcnow_iso()
                refreshed += 1
            except AuthenticationError as err:
                record.available = False
                record.status = "credential_missing"
                record.last_error = str(err)
                self._create_credential_issue(record.base_url)
                failed += 1
            except PrivateInstallerError as err:
                record.last_error = str(err)
                record.last_checked = utcnow_iso()
                failed += 1
        await self.store.async_save(self.process_marker)
        self._notify("refreshed", package_id or "")
        if package_id is None:
            await self.async_reconcile_requirements()
        return {"refreshed": refreshed, "failed": failed}

    async def async_remove(self, package_id: str, *, confirm: bool = False) -> OperationResult:
        """Remove one managed package and its owned Lovelace resource."""
        record = self.store.packages.get(package_id)
        if record is None:
            raise PackageNotFoundError(package_id)
        if record.package_type == PACKAGE_INTEGRATION and record.integration_domain == DOMAIN:
            raise SelfRemovalError(
                "Private Installer cannot remove itself; retain it for managed recovery and updates"
            )
        if not confirm:
            raise RemovalNotConfirmedError(
                "Removal requires explicit confirmation because managed files and persistent data "
                "will be deleted"
            )
        operation_id = uuid.uuid4().hex
        async with self._mutation_lock:
            if await self._async_journal_pending():
                raise StorageError(
                    "Pending transaction recovery; reload Private Installer before another mutation"
                )
            target = self._target(record)
            staging = target.parent / f".{target.name}.{operation_id}.staging"
            staging.mkdir(parents=True, exist_ok=False)
            transaction = DirectoryTransaction(
                operation_id,
                target,
                staging,
                self.journal_directory,
                {
                    "package_id": package_id,
                    "previous_record": record.to_dict(),
                    "previous_restart_required": self.store.restart_required,
                },
            )
            await self._await_io(self.hass.async_add_executor_job(transaction.begin))
            previous_restart_required = self.store.restart_required
            try:
                self._progress(
                    operation_id, package_id, "remove", "installing", 70, "Removing files"
                )
                await self._await_io(self.hass.async_add_executor_job(transaction.swap))
                if target.exists():
                    await self._await_io(self.hass.async_add_executor_job(shutil.rmtree, target))
                if record.package_type == PACKAGE_PLUGIN:
                    await self.frontend.async_remove_resource(package_id)
                self.store.packages.pop(package_id)
                if record.package_type == PACKAGE_INTEGRATION:
                    self.store.restart_required = True
                await self._await_io(self.store.async_save(self.process_marker))
                await self._await_io(self.hass.async_add_executor_job(transaction.commit))
            except BaseException:
                if transaction.committed:
                    raise
                await self._await_io(self.hass.async_add_executor_job(transaction.rollback, False))
                self.store.packages[package_id] = record
                if record.package_type == PACKAGE_PLUGIN and record.resource_url:
                    await self.frontend.async_set_resource(package_id, record.resource_url)
                self.store.restart_required = previous_restart_required
                await self._await_io(self.store.async_save(self.process_marker))
                await self._await_io(self.hass.async_add_executor_job(transaction.finish_rollback))
                raise
            restart = record.package_type == PACKAGE_INTEGRATION
            if restart:
                with suppress(OSError):
                    await self.hass.async_add_executor_job(
                        prune, self.requirements_directory, package_id, None
                    )
                self._clear_requirements_issue(package_id)
                self._create_restart_issue()
            self._progress(operation_id, package_id, "remove", "complete", 100, "Package removed")
            self._notify("removed", package_id)
            return OperationResult(
                operation_id=operation_id,
                package_id=package_id,
                changed=True,
                installed_version=None,
                latest_version=None,
                restart_required=restart,
                resource_url=None,
            )

    def public_state(self) -> dict[str, Any]:
        """Return the token-free WebSocket state."""
        domains = [
            {
                "domain_id": credential.subentry_id,
                "provider": credential.provider,
                "base_url": credential.base_url,
                "status": "ready",
                "installed_count": sum(
                    record.base_url == credential.base_url
                    for record in self.store.packages.values()
                ),
            }
            for credential in sorted(self.credentials.values(), key=lambda item: item.base_url)
        ]
        packages = []
        for record in sorted(
            self.store.packages.values(), key=lambda item: item.display_name.casefold()
        ):
            data = record.to_dict()
            data["update_available"] = record.update_available
            data["can_remove"] = not (
                record.package_type == PACKAGE_INTEGRATION and record.integration_domain == DOMAIN
            )
            config_entry_count = (
                len(self.hass.config_entries.async_entries(record.integration_domain))
                if record.package_type == PACKAGE_INTEGRATION and record.integration_domain
                else 0
            )
            data["config_entry_count"] = config_entry_count
            data["configured"] = config_entry_count > 0
            if record.repository_private:
                data["release_url"] = None
            packages.append(data)
        return {
            "domains": domains,
            "packages": packages,
            "restart_required": self.store.restart_required,
        }

    def _target_for(self, package_type: str, package_id: str, resolved: ResolvedPackage) -> Path:
        if package_type == PACKAGE_INTEGRATION:
            if not resolved.integration_domain:
                raise InvalidManifestError("Integration domain was not resolved")
            return self.component_directory / resolved.integration_domain
        return self.plugin_directory / package_id

    def _target(self, record: PackageRecord) -> Path:
        target = self.config_directory / record.target_path
        if not target.resolve().is_relative_to(self.config_directory.resolve()):
            raise TargetCollisionError("Stored target escaped the Home Assistant configuration")
        return target

    def _is_self_install_target(
        self, package_type: str, resolved: ResolvedPackage, target: Path
    ) -> bool:
        return (
            package_type == PACKAGE_INTEGRATION
            and resolved.integration_domain == DOMAIN
            and target == self.component_directory / DOMAIN
        )

    @staticmethod
    def _version_matches(record: PackageRecord, version: ResolvedVersion) -> bool:
        if record.channel == CHANNEL_RELEASE:
            return record.installed_version == version.display_version
        return record.installed_sha == version.full_sha

    @staticmethod
    def _validate_home_assistant(manifest: HacsManifest) -> None:
        if manifest.homeassistant and AwesomeVersion(HA_VERSION) < manifest.homeassistant:
            raise InvalidManifestError(
                f"Package requires Home Assistant {manifest.homeassistant} or newer"
            )

    @staticmethod
    def _result(
        operation_id: str, record: PackageRecord, *, changed: bool, operation: str | None = None
    ) -> OperationResult:
        return OperationResult(
            operation_id=operation_id,
            package_id=record.package_id,
            changed=changed,
            installed_version=record.installed_version,
            latest_version=record.latest_version,
            restart_required=record.restart_required,
            resource_url=record.resource_url,
            operation=operation,
            installed_sha=record.installed_sha,
            payload_sha256=record.payload_sha256,
            adoption_archive=record.adoption_archive,
        )

    @staticmethod
    def _issue_id(base_url: str) -> str:
        return f"credential_missing_{uuid.uuid5(uuid.NAMESPACE_URL, base_url).hex}"

    def _create_credential_issue(self, base_url: str) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(base_url),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="credential_missing",
            translation_placeholders={"base_url": base_url},
        )

    def _create_requirements_issue(self, record: PackageRecord, error: str) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            f"{REQUIREMENTS_ISSUE_PREFIX}{record.package_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="requirements_failed",
            translation_placeholders={"name": record.display_name, "error": error},
        )

    def _clear_requirements_issue(self, package_id: str) -> None:
        ir.async_delete_issue(self.hass, DOMAIN, f"{REQUIREMENTS_ISSUE_PREFIX}{package_id}")

    def _create_restart_issue(self) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            RESTART_ISSUE_ID,
            is_fixable=True,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="restart_required",
        )

    def _clear_restart_state_after_restart(self) -> bool:
        if not self.store.process_marker or self.store.process_marker == self.process_marker:
            return False
        for record in self.store.packages.values():
            record.restart_required = False
            if record.status == "restart_required":
                record.status = "ready"
        self.store.restart_required = False
        ir.async_delete_issue(self.hass, DOMAIN, RESTART_ISSUE_ID)
        return True
