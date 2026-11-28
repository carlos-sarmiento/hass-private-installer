# Changelog

All notable project changes are documented here.

## 2026.11.27.1

- Check for interrupted transaction journals in the executor instead of the
  event loop. Home Assistant reported the directory scan as a blocking call on
  every refresh, install, update, and removal.

## 2026.11.27

- Prepare managed integrations' Python requirements for offline use: build
  wheels and a persistent site directory at install and update, rewrite
  direct-URL requirements to exact pins, and put the site directories on
  `sys.path` before dependent integrations load. Integrations then load after
  a container recreation or a start without network access.
- Backfill offline requirements for existing integrations on refresh, with a
  repair issue while preparation fails.

## 2026.11.01

- Add separate administrator-confirmed adoption of unowned integrations with
  permanent complete original archives, audit provenance, and restart feedback.
- Keep normal install collision protection; reject invalid domains, manifests,
  other owners, symlinks, and unsupported frontend adoption.
- Recover pre-swap crashes without deleting untouched originals and retain
  recovery journals until ownership restoration is durably persisted.

## 2026.08.25.1

- Rebuilt the sidebar as a native Home Assistant management surface with
  durable per-package feedback, copyable identifiers and plugin resource URLs,
  accessible dialogs, credential health, and direct restart-repair navigation.
- Added safe in-place channel changes and protected Private Installer from
  removing itself.
- Persisted the global restart obligation after package removal and added
  configured-integration warnings before deleting custom integration code.
- Split GitHub and Forgejo credential forms, masked token inputs, corrected
  canonical documentation links, and documented least-privilege token access.

## 2026.08.25

- Move downloaded integration manifest reads and frontend asset writes off the
  Home Assistant event loop.

## 2026.08.24.1

- Allow Private Installer to adopt its existing manually installed component
  directory so that it can install and update itself.

## 2026.08.24

- Added a persistent, fixable Home Assistant repair issue after custom
  integration installs, updates, and removals require a restart.
- Added a confirmation flow that can restart Home Assistant directly from the
  repair issue.
- Clear pending restart state only after a real Home Assistant process restart,
  while preserving it across config entry reloads.

## 2026.08.22

- Added authenticated GitHub and Forgejo repository providers with strict
  redirect token isolation.
- Added HACS-compatible custom integration and frontend plugin installation.
- Added stable release, `main`, and `master` channels.
- Added transactional install, update, remove, rollback, and startup recovery.
- Added Lovelace resource management and an unauthenticated static plugin
  endpoint.
- Added administrator-only services and sidebar management panel.
- Added one manual update entity per installed repository with six-hour checks.
- Added Home Assistant config flow credentials, credential repair issues, and
  token-free public state.
- Added Forgejo CI and calendar-version release automation with a standalone
  `private_installer.zip` artifact.
