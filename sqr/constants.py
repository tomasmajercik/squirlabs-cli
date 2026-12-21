"""Display constants. The product name comes only from APP_NAME."""

APP_NAME = "SquirLabs"
DEFAULT_ENV = "prod"  # fresh installs (no config.toml)
LEGACY_DEFAULT_ENV = "local"  # an existing config.toml without `active_env`
PROD_API_URL = "https://api.squirlabs.com"
PROD_CONSOLE_URL = "https://console.squirlabs.com"
LOCAL_API_URL = "http://localhost:8000"
DEFAULT_API_URL = LOCAL_API_URL  # fallback for a profile without api_url
SQUIRREL = "🐿 "
API_LEVEL = 2  # sent as X-Sqr-Api; servers refuse older CLIs (task numbers changed)
