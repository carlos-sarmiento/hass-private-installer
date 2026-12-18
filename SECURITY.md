# Security policy

This policy covers the Private Installer Home Assistant integration and its
sidebar frontend.

## Reporting a vulnerability

Report vulnerabilities privately through GitHub private vulnerability
reporting:

<https://github.com/carlos-sarmiento/hass-private-installer/security/advisories/new>

Do not open public issues, discussions, or pull requests for security bugs.

Include the affected version or commit, the Home Assistant version, steps to
reproduce, and the impact you observed. Never include real access tokens; use
a revoked or synthetic token in any example.

## Supported versions

Only the latest release receives security fixes.

## Scope

Private Installer stores provider access tokens and installs code that Home
Assistant executes. Reports about token disclosure, authorization bypasses of
the administrator-only services and WebSocket commands, archive extraction
escapes, and writes outside the managed directories are in scope.

Code installed from a repository you chose runs with Home Assistant's
privileges by design; a malicious package you installed yourself is not a
vulnerability in Private Installer.
