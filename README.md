# Private Installer

Private Installer is a Home Assistant custom integration for installing and
maintaining HACS-compatible custom integrations and frontend plugins from
private GitHub repositories and arbitrary Forgejo servers.

It deliberately is not a store. Give it a repository URL, package type, and
channel; it installs the package and creates a manual update entity. An
admin-only sidebar provides the same install, refresh, update, and remove
operations as the services.

## Compatibility

| Component      | Supported value                  |
| -------------- | -------------------------------- |
| Home Assistant | 2026.10 or later                 |
| Providers      | GitHub and Forgejo               |
| Transport      | Verified HTTPS                   |
| Package types  | `integration` and `plugin`       |
| Channels       | `release`, `main`, and `master`  |
| Releases       | Latest stable release only       |
| Authentication | One required token per base URL  |

GitHub Enterprise, plain HTTP Forgejo servers, prereleases, arbitrary tags,
and package discovery are not supported.

## Install Private Installer

Installing takes a release ZIP, a Home Assistant restart, and one provider
credential.

### Get the release ZIP

Download `private_installer.zip` from the
[latest release](https://github.com/carlos-sarmiento/hass-private-installer/releases/latest),
or build it from source. Building needs Git, Python 3, and Node.js 22 or later
with npm.

```bash
git clone https://github.com/carlos-sarmiento/hass-private-installer.git
cd hass-private-installer
npm ci
npm run build
python3 scripts/build_release.py
```

The build writes `private_installer.zip` to the repository root.

### Install it in Home Assistant

1. Create `<config>/custom_components/private_installer` in the Home Assistant
   configuration directory.
2. Extract the ZIP contents directly into that directory. `manifest.json`
   should be at
   `<config>/custom_components/private_installer/manifest.json`.
3. Restart Home Assistant.
4. Open **Settings → Devices & services → Add integration**, search for
   **Private Installer**, and add the first provider credential.

Add more provider domains from the Private Installer integration's
**Configure** menu. Each credential is a Home Assistant config subentry and is
kept out of service responses, WebSocket responses, entity state, and logs.

For GitHub, create a fine-grained personal access token for the repository owner,
limit repository access to the private repositories Private Installer will
manage, and grant the token read-only **Contents** permission. GitHub also adds
the required read-only **Metadata** permission. The GitHub endpoint is fixed at
`https://github.com`, so setup does not ask for a base URL.

For Forgejo, create a personal access token for an account that can read the
intended private repositories and select the `read:repository` scope. Enter the
server's complete HTTPS base URL, including any path prefix.

Setup calls the provider's version and current-user endpoints. This proves that
the server is reachable and the token authenticates, but it cannot prove access
to an intended private repository because no repository has been selected yet.
Repository access is verified on first install or refresh; a repository access
failure means the token's repository selection, permission, or owning account
access must be corrected.

To let Private Installer manage its own updates, install
`https://github.com/carlos-sarmiento/hass-private-installer` as an
`integration` package after configuring a GitHub credential. It safely adopts
the existing manually installed `<config>/custom_components/private_installer`
directory and then exposes its future releases through its update entity.

## Install a package

Use the **Private Installer** sidebar, or call
`private_installer.install` as an administrator:

```yaml
action: private_installer.install
data:
  repository_url: https://git.example.net/team/weather-card
  package_type: plugin
  channel: release
  repository_path: ""
response_variable: install_result
```

`repository_url` must be the canonical HTTPS repository URL and must match a
configured provider base URL. `repository_path` supports a HACS package located
in a repository subdirectory. It must be a safe repository-relative path.

Every installed repository receives an `update` entity. Private Installer
checks at startup and every six hours. Updates remain manual.

## Services

All services require a Home Assistant administrator. Mutation services are
serialized, awaited, and can return structured response data.

| Service                            | Required fields                  | Optional fields              |
| ---------------------------------- | -------------------------------- | ---------------------------- |
| `private_installer.install`        | `repository_url`, `package_type` | `channel`, `repository_path` |
| `private_installer.update`         | `package_id`                     | None                         |
| `private_installer.change_channel` | `package_id`, `channel`          | None                         |
| `private_installer.remove`         | `package_id`, `confirm`          | None                         |
| `private_installer.refresh`        | None                             | `package_id`                 |

The install, update, channel-change, and remove responses include the operation
and package IDs, whether files changed, installed and latest versions, restart
state, and the plugin resource URL when applicable. Refresh returns `refreshed`
and `failed` counts. Removal requires `confirm: true`; this explicit
confirmation acknowledges permanent deletion of managed files and declared
persistent data.

## Installation behavior

Package type determines the target layout, reload behavior, and frontend
resource handling.

### Custom integrations

Private Installer validates `manifest.json`, installs into
`<config>/custom_components/<domain>`, and creates a fixable Home Assistant
repair issue after an install, update, or removal requires a restart. The
repair flow can restart Home Assistant after confirmation.

Normal install never overwrites an existing target that it does not own.
Its existing self-management exception is limited to the exact
`<config>/custom_components/private_installer` directory, which it may adopt
during its first self-install.

### Offline integration requirements

Home Assistant installs `manifest.json` requirements into the container's own
site-packages. Recreating the container (for example a Watchtower image
update) discards them, and Home Assistant re-downloads a direct-URL
requirement such as `name @ https://…/archive/v1.tar.gz` on every start. A
start without network access then leaves the integration unloaded until the
next restart.

When it installs or updates an integration, Private Installer therefore also
prepares every requirement that the running Home Assistant image does not
already satisfy:

1. `pip wheel` builds or downloads wheels for those requirements and their
   dependencies, using Home Assistant's package constraints, into
   `<config>/.storage/private_installer/requirements/<package-id>/<key>/wheels`.
2. `uv pip install --offline --no-index` installs them from that directory into
   `…/<key>/site/<python-tag>`.
3. The installed `manifest.json` is rewritten: each direct-URL requirement
   becomes the exact `name==version` that was built, `private_installer` is
   added to `dependencies`, and the declared requirements are recorded under a
   `private_installer` key.

At startup, Private Installer appends each package's site directory to the end
of `sys.path` before Home Assistant processes dependent integrations. Image
packages always take precedence. Home Assistant then sees the pinned
requirements as installed and makes no network request. If the Python version
changes with a new image, the site directory is reinstalled from the cached
wheels without network access.

If a package's offline requirements cannot be used at startup (lock missing or
stale, or the site directory cannot be rebuilt offline), its manifest gets its
declared requirements back, on disk and in memory, before Home Assistant
processes them. Home Assistant then installs them from their declared source,
as it did before this feature. A name that came from a direct URL is never
looked up on a package index, and rebuilds always start from the declared
requirements.

Requirements count as satisfied by the image only when Home Assistant core
depends on that package; packages Home Assistant installed at runtime are not
part of the image and are prepared like any other missing requirement. A failure
to prepare requirements fails the install or update without changing files.
Integrations installed before this feature, or whose lock is missing, are
prepared on the next refresh (startup and every six hours); failures there leave
the working install untouched and raise a repair issue until a later refresh
succeeds. The prepared requirements apply from the next Home Assistant start.
Removing a package deletes its requirements directory.

A new requirement version is picked up when the integration itself changes:
updating a package whose manifest names a new requirement version builds a new
cache, and the old one is deleted after the update commits.

### Explicit adoption of an unmanaged integration

Adoption is an administrator-only migration, not an install collision bypass.
Take a full Home Assistant configuration backup first, including integration
storage and the existing component. In the sidebar choose **Adopt integration**
and enter the existing domain, or call `private_installer.adopt` with response
data enabled and these service data fields:

```yaml
repository_url: https://forgejo.example.com/OWNER/REPOSITORY
package_type: integration
channel: release
expected_domain: your_integration_domain
confirm: true
```

The confirmed domain must match both existing and downloaded manifests. The
existing target must be a real, unowned integration directory; symlinks,
special files, already managed packages, other owners, and frontend adoption
are rejected. Normal install continues to reject unmanaged collisions.

Adoption retains the complete original directory (including manifest, hidden
files, and locally unique files) at the returned `adoption_archive` path,
relative to the Home Assistant configuration directory. It is stored under
`.storage/private_installer/adoptions/<operation_id>/original`, alongside an
`audit.json` recording repository/package identity, selected version/SHA when
provided, actual operation time, and the initiating HA user ID (or null for a
system-originated service). No credentials are recorded. The response includes
`operation: adopt`, package ID, version, installed commit SHA (null when
unavailable), `payload_sha256` of the exact downloaded ZIP/asset, archive path,
and restart requirement. Branch source downloads use the resolved immutable
commit SHA rather than a moving branch name.

Failed attempts retain audit-only directories with `outcome: rolled_back`;
successful attempts record `outcome: committed`. Invalid recovery journals are
retained with an `.invalid` suffix and logged, without touching their referenced
data. A recovery I/O failure blocks integration setup and leaves its journal
for retry after the filesystem/storage problem is resolved.

The archive is retained indefinitely, including across updates and package
removal; there is no automatic pruning or restore endpoint. Do not delete it
until you have independently verified any unique files are unnecessary and
have another backup. Review the archive before removing any retained data.

The new active tree contains repository code, plus the existing HACS-declared
`persistent_directory` copied into place. Undeclared local files/data remain
in the original archive; they are NOT silently merged into new executable
code. If an integration needs undeclared local data in its active tree, stop
and resolve that data contract before adoption. Adoption never removes or
re-adds config entries and does not modify other HA/integration storage. It
does not reload the running integration; a Home Assistant restart is required.
Quiesce integrations that write inside their code directory before adoption,
or use a maintenance window: concurrent writes by integration code are not
transactionally coordinated with the installer.

A failed or interrupted adoption restores the original unowned tree and
ownership metadata before journal recovery is acknowledged. A successful
adoption is a committed installation: to roll it back, stop Home Assistant
and restore the full pre-adoption configuration backup, then start HA again.
This also restores ownership and any data migrations made after restart.
Do not remove/re-add integration entries or hand-edit installer storage.
The retained original is available for inspection/data recovery, but is not
by itself a full HA database/configuration rollback.

### Frontend plugins

Plugin files are installed under `<config>/www/private_installer/<package_id>`
and served from `/private_installerfiles/<package_id>/...`. The route is
unauthenticated, matching Home Assistant's normal `/local` and HACS frontend
resource behavior. Do not place secrets in frontend bundles.

In Lovelace storage mode, Private Installer creates and updates a module
resource automatically. In YAML mode it leaves configuration untouched; use
the `resource_url` returned by the service or shown in the sidebar in the
dashboard resource configuration.

### Updates and removal

Release installs follow the provider's latest stable release tag. Branch
installs follow the exact head SHA of `main` or `master`. File changes use a
journaled directory swap and roll back if filesystem, resource, or metadata
persistence fails. Startup recovery restores any operation interrupted by a
Home Assistant or host failure.

Use `private_installer.change_channel` or the package card to switch an owned
package among `release`, `main`, and `master` in place. Channel changes use the
same transaction as an update and preserve a declared persistent directory.

Removing a package removes only its managed files and, for a plugin, its owned
Lovelace resource. Before removing a custom integration, remove or resolve its
configured instances under **Settings → Devices & services**; the sidebar
detects those instances, warns explicitly, and links to the integration's
settings. Private Installer cannot remove its own managed integration record.

Removing a custom integration still requires a Home Assistant restart. The
global restart obligation and shared repair issue survive package removal and
config entry reloads, including removal of the last managed package, and clear
only after a new Home Assistant process starts. The sidebar restart banner
links to the repair flow.

## Supported hacs.json fields

`hacs.json` is optional. Its `name` field is also optional, but must be a
non-empty string when present.

| Field                  | Behavior                                                      |
| ---------------------- | ------------------------------------------------------------- |
| `name`                 | Display name                                                  |
| `content_in_root`      | Treat repository root as integration contents                 |
| `zip_release`          | Install an integration from the named release ZIP asset       |
| `filename`             | Release ZIP name or exact frontend entry filename             |
| `hide_default_branch`  | Reject `main` and `master` installs                           |
| `homeassistant`        | Require at least the declared Home Assistant version          |
| `persistent_directory` | Preserve a safe relative integration directory across updates |

For normal integration source archives, exactly one directory must exist under
`custom_components`, and its directory name must match the integration domain.
For plugins, Private Installer searches `dist` and then the repository root
using the explicit `filename` or standard HACS-style JavaScript names.

## Failure and security model

- Tokens are attached only to the configured API origin. Redirects to another
  origin never receive the token.
- Archives reject path traversal, links, special files, encrypted entries,
  duplicate case-insensitive paths, excessive entry counts, and oversized
  files or expansion.
- Downloads are limited to 100 MiB, individual extracted files to 50 MiB, and
  total extracted content to 300 MiB.
- A missing or rejected credential preserves installed files, marks affected
  packages unavailable, and creates a Home Assistant repair issue.
- Release URLs for private repositories are omitted from entity and sidebar
  state.
- HACS can coexist with Private Installer, but both tools cannot own the same
  installation target.

Installing a custom repository executes its Python or JavaScript code with the
same trust implications as any other Home Assistant custom component. Review
the repository and its release process before installing it.

## Development

Python dependencies are managed with `uv`; frontend dependencies use npm.

```bash
uv sync --frozen --group dev --group homeassistant --no-install-project
npm ci
./scripts/ci-local.sh
```

The quality gate checks version consistency, Python lint and tests, TypeScript,
frontend tests and build, the release ZIP, and Markdown formatting.

The project uses calendar versions. Python and Home Assistant metadata use
`YYYY.MM.DD[.N]`; npm uses `YYYY.M.D[-N]`; release tags use `vYYYY.MM.DD[.N]`.

## Security

Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

Copyright (C) 2026 Carlos G. Sarmiento.

Private Installer is free software: you can redistribute it and/or modify it
under the terms of the GNU Affero General Public License as published by the
Free Software Foundation, either version 3 of the License, or (at your option)
any later version. See [LICENSE](LICENSE) for the full text.
