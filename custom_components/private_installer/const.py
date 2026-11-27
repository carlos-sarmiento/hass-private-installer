"""Constants for Private Installer."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "private_installer"
RESTART_ISSUE_ID: Final = "restart_required"
REQUIREMENTS_ISSUE_PREFIX: Final = "requirements_failed_"
REQUIREMENTS_DIRECTORY: Final = "requirements"
PLATFORMS: Final = ["update"]

STORE_KEY: Final = f"{DOMAIN}.repositories"
STORE_VERSION: Final = 1
CONTROLLER_UNIQUE_ID: Final = DOMAIN
SUBENTRY_TYPE_CREDENTIAL: Final = "credential"

CONF_PROVIDER: Final = "provider"
CONF_BASE_URL: Final = "base_url"
CONF_TOKEN: Final = "token"

PROVIDER_GITHUB: Final = "github"
PROVIDER_FORGEJO: Final = "forgejo"
PACKAGE_INTEGRATION: Final = "integration"
PACKAGE_PLUGIN: Final = "plugin"
CHANNEL_RELEASE: Final = "release"
CHANNEL_MAIN: Final = "main"
CHANNEL_MASTER: Final = "master"

PROVIDERS: Final = (PROVIDER_GITHUB, PROVIDER_FORGEJO)
PACKAGE_TYPES: Final = (PACKAGE_INTEGRATION, PACKAGE_PLUGIN)
CHANNELS: Final = (CHANNEL_RELEASE, CHANNEL_MAIN, CHANNEL_MASTER)

UPDATE_INTERVAL: Final = timedelta(hours=6)
MAX_DOWNLOAD_BYTES: Final = 100 * 1024 * 1024
MAX_EXTRACTED_BYTES: Final = 300 * 1024 * 1024
MAX_FILE_BYTES: Final = 50 * 1024 * 1024
MAX_ARCHIVE_ENTRIES: Final = 20_000

PLUGIN_DIRECTORY: Final = "www/private_installer"
PLUGIN_URL_PREFIX: Final = "/private_installerfiles"
PANEL_URL_PREFIX: Final = "/private-installer-static"
PANEL_PATH: Final = "private-installer"

EVENT_PROGRESS: Final = f"{DOMAIN}_operation_progress"
EVENT_CHANGED: Final = f"{DOMAIN}_packages_changed"
