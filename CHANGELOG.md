# Changelog

All notable project changes are documented here.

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
