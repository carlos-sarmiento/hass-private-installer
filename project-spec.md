# Private Installer project specification

This specification records the product behavior and implementation boundaries
for the initial production release.

## Product intent

Private Installer gives a Home Assistant administrator a direct, managed path
from an authenticated Git repository to an installed custom integration or
frontend plugin. It addresses private and self-hosted repositories without
recreating HACS discovery, curation, or store features.

The primary unit is an explicit repository installation. The administrator
supplies the canonical URL, package type, channel, and optional repository
subpath. Private Installer resolves the source, validates its layout, commits
its files transactionally, records ownership, and exposes future versions as a
manual Home Assistant update entity.

## Fixed decisions

| Area                  | Decision                                                            |
| --------------------- | ------------------------------------------------------------------- |
| Integration domain    | `private_installer`                                                 |
| Home Assistant target | 2026.10 or later; tests pin the newest test-harness release         |
| Providers             | GitHub.com and arbitrary Forgejo HTTPS base URLs                    |
| Credentials           | Required token per configured base URL                              |
| Configuration         | Singleton controller entry plus credential subentries               |
| Package types         | Explicit `integration` or `plugin`                                  |
| Channels              | Explicit `release`, `main`, or `master`; default `release`          |
| Release policy        | Latest stable only; no prerelease or version selection              |
| Update policy         | Startup and six-hour checks; manual installation                    |
| User interfaces       | Admin sidebar, admin services, and update entities                  |
| Integration reload    | Fixable repair followed by Home Assistant process restart           |
| Plugin reload         | Versioned Lovelace resource URL                                     |
| Coexistence           | HACS allowed; unmanaged target collision fails except self-adoption |
| Distribution          | Standalone ZIP attached to calendar-version GitHub releases         |

## Functional requirements

The following requirements define the configuration, source resolution,
package lifecycle, state, and administrator interface contracts.

### Configuration

- The integration can be configured only once.
- Initial configuration creates the controller and first credential subentry.
- Credential subentries contain provider, normalized base URL, and token.
- GitHub always normalizes to `https://github.com`.
- Forgejo requires verified HTTPS and may include a path prefix.
- Credentials can be added and reconfigured through Home Assistant's config
  entry interface.
- Tokens never appear in package state, service results, WebSocket state,
  entity state, events, or logs.

### Repository providers

- Use authenticated provider REST APIs rather than Git subprocesses.
- Support repository metadata, stable latest release, exact branch head,
  repository file, source ZIP, and release asset retrieval.
- Use GitHub bearer authentication and Forgejo token authentication.
- Attach credentials only to the expected provider API or Forgejo origin.
- Follow at most five redirects and strip authentication on a cross-origin
  redirect.
- Retry HTTP 429, 502, 503, and 504 responses with bounded backoff.
- Map authentication, repository, release, branch, download, and size failures
  to stable public error codes.

### Source formats

- `hacs.json` is optional.
- Support only installation-related HACS fields: `name`, `content_in_root`,
  `zip_release`, `filename`, `hide_default_branch`, `homeassistant`, and
  `persistent_directory`.
- For integrations, require a valid Home Assistant `manifest.json` with domain,
  name, and version.
- A normal integration archive contains exactly one package under
  `custom_components`; `content_in_root` and release ZIPs contain the package
  files at their selected root.
- For plugins, search `dist` before repository root and use either the explicit
  filename or deterministic HACS-style filename candidates.
- A repository subpath is normalized before any provider or filesystem use.

### Package lifecycle

- Package identity is stable across versions and derived from provider, base
  URL, repository, package type, and repository subpath.
- Install is idempotent for a package already owned on the same channel.
- Changing a package channel requires removal and a fresh installation.
- Updating to the currently installed release tag or branch SHA is a no-op.
- Integration targets are `custom_components/<integration-domain>`.
- Plugin targets are `www/private_installer/<package-id>`.
- Existing targets not recorded as owned fail without modification.
- The exact `custom_components/private_installer` target may be adopted during
  the first installation of Private Installer itself.
- A declared persistent integration directory is copied from the installed
  target into staging before an update swap.
- Directory mutations use a journal, staging directory, atomic rename, backup,
  commit, and rollback.
- Startup recovers incomplete transactions before accepting new operations.
- Integration mutations set a restart-required state until the next Home
  Assistant process.
- Integration mutations create one persistent, fixable restart repair issue.
  The repair survives config entry reloads, can restart Home Assistant after
  confirmation, and clears only after a new Home Assistant process starts.
- Plugin installs create or update their owned Lovelace module resource in
  storage mode and return the resource URL for YAML mode.
- Removal deletes only the owned directory and resource, and an integration's
  offline requirements directory.
- Integration install and update prepare offline requirements: requirements
  the running image does not satisfy are built into a per-package wheel cache
  and installed into an interpreter-specific site directory under
  `.storage/private_installer/requirements`. Direct-URL requirements in the
  installed manifest are rewritten to the built `name==version`, and the
  manifest gains a `private_installer` dependency. A preparation failure fails
  the operation without changing files.
- Component setup appends committed site directories to the end of
  `sys.path`, rebuilding a missing interpreter-specific directory from cached
  wheels without network access. When that fails, or the lock does not match
  the declared requirements, the manifest's declared requirements are restored
  on disk and in memory; a direct-URL name is never resolved on an index.
- Refresh prepares missing offline requirements for already installed
  integrations without a restart repair; failures raise a per-package repair
  issue and retry on the next refresh.

### State and updates

- Persist package records through Home Assistant's versioned storage helper.
- Refresh packages at startup, every six hours, and on explicit request.
- Create one update entity per installed repository.
- Update entities expose installed and latest identifiers, availability,
  release notes, restart status, and manual installation.
- Do not expose release URLs for private repositories.
- Missing credentials do not remove files. They set affected records
  unavailable and create a Home Assistant repair issue.
- Private Installer can own its repository record and update itself through
  the same update entity and package lifecycle as other integrations.

### Interfaces

- Register admin-only `install`, `update`, `remove`, and `refresh` services.
- Service handlers await completion and support structured responses.
- Register equivalent admin-only WebSocket commands.
- Publish operation progress events for the sidebar.
- The sidebar supports install, list, search, filter, refresh, update, remove,
  provider status, restart state, progress, and errors.
- The sidebar uses Home Assistant theme variables, responsive layout, dark
  mode, safe areas, and reduced-motion preferences.

## Safety bounds

| Bound                    | Limit          |
| ------------------------ | -------------- |
| Redirects                | 5              |
| Provider attempts        | 3              |
| Download                 | 100 MiB        |
| Extracted file           | 50 MiB         |
| Total extracted content  | 300 MiB        |
| Archive entries          | 20,000         |

Archive extraction rejects absolute paths, traversal, backslashes, null bytes,
case-insensitive duplicates, encrypted entries, symlinks, device files, and
other special entries. Every extracted target remains inside its destination.
Stored target paths are checked again before removal or update.

## Non-goals

- Repository or package discovery, browsing, recommendation, or curation.
- A public package store or HACS replacement catalog.
- GitHub Enterprise or providers other than GitHub.com and Forgejo.
- Plain HTTP or disabled TLS verification.
- Prereleases, arbitrary versions, downgrade selection, or automatic updates.
- Git subprocesses, SSH repository URLs, or deployment-key management.
- Package categories other than integrations and frontend plugins.
- Hot-reloading Python integrations.
- Managing Home Assistant or this integration through Ansible.

## Distribution and verification

- Python and integration versions use `2026.08.25`; npm uses `2026.8.25`; the
  release tag is `v2026.08.25`.
- CI installs locked Python and npm dependencies, runs all checks, builds the
  frontend, and builds the release archive.
- Releases are published on GitHub with the calendar-version tag printed by
  `scripts/check_versions.py --tag`.
- The release ZIP contains the integration at archive root and includes the
  compiled sidebar bundle. It excludes tests, source maps, caches, development
  dependencies, and credentials.
- The project is licensed under AGPL-3.0-or-later; the release ZIP is built
  from the licensed source tree.
