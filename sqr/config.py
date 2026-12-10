"""Config files under $XDG_CONFIG_HOME/sqr (default ~/.config/sqr).

- config.toml: non-secret settings. `active_env` and `[profiles.<name>] api_url = "..."`.
- credentials.toml (mode 600): per-profile tokens.
  `[profiles.<name>] agent_name, agent_token, user_token, email` (accounts mode, from `sqr login`)
  or `agent_name, agent_token, owner_token` (local mode).

The active profile: `--env` flag > SQR_ENV > config `active_env` > default. The default is "prod"
when there is no config.toml (fresh install) and "local" when the file exists without
`active_env` (so an existing user is never switched to prod silently).
Profiles may carry an optional `console_url`.
"""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomli_w

from sqr.constants import (
    DEFAULT_API_URL,
    DEFAULT_ENV,
    LEGACY_DEFAULT_ENV,
    LOCAL_API_URL,
    PROD_API_URL,
    PROD_CONSOLE_URL,
)

CONSOLE_URL_ENV = "SQR_CONSOLE_URL"
DEFAULT_CONSOLE_URL = "http://localhost:5173"


def console_url() -> str:
    """Base URL of the web console, no trailing slash.

    SQR_CONSOLE_URL, else the active profile's `console_url`, else the production console for
    the prod profile (or an api_url of the production API), else the local dev console.
    """
    env = os.environ.get(CONSOLE_URL_ENV)
    if env:
        return env.rstrip("/")
    try:
        name = active_env_name()
        prof = load_config()["profiles"].get(name) or {}
    except (OSError, ValueError):  # unreadable or invalid config: fall back to the default
        return DEFAULT_CONSOLE_URL
    explicit = prof.get("console_url")
    if explicit:
        return str(explicit).rstrip("/")
    if str(prof.get("api_url") or "").rstrip("/") == PROD_API_URL:
        return PROD_CONSOLE_URL
    return DEFAULT_CONSOLE_URL


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "sqr"


def config_path() -> Path:
    return config_dir() / "config.toml"


def credentials_path() -> Path:
    return config_dir() / "credentials.toml"


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def _write(path: Path, data: dict[str, Any], mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    # Create with the final mode from the start, so secrets are never world-readable.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode if mode is not None else 0o644)
    with os.fdopen(fd, "wb") as f:
        tomli_w.dump(data, f)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def load_config() -> dict[str, Any]:
    data = _read(config_path())
    profiles = data.setdefault("profiles", {})
    profiles.setdefault("prod", {"api_url": PROD_API_URL})
    profiles.setdefault("local", {"api_url": LOCAL_API_URL})
    return data


def save_config(data: dict[str, Any]) -> None:
    _write(config_path(), data)


def load_credentials() -> dict[str, Any]:
    return _read(credentials_path())


def save_credentials(data: dict[str, Any]) -> None:
    _write(credentials_path(), data, mode=0o600)


@dataclass
class Profile:
    name: str
    api_url: str
    agent_name: str | None
    agent_token: str | None
    owner_token: str | None
    user_token: str | None = None
    email: str | None = None

    @property
    def me_token(self) -> str | None:
        """Token for acting as yourself: the user token, else the local owner token."""
        return self.user_token or self.owner_token


def _default_env() -> str:
    """prod for a fresh install; local when a config.toml exists but names no active env."""
    return LEGACY_DEFAULT_ENV if config_path().exists() else DEFAULT_ENV


def active_env_name(override: str | None = None) -> str:
    if override:
        return override
    env = os.environ.get("SQR_ENV")
    if env:
        return env
    return str(load_config().get("active_env") or _default_env())


def get_profile(env: str | None = None) -> Profile:
    """The profile for `env` (or the active one). Raises KeyError if it does not exist."""
    name = active_env_name(env)
    cfg = load_config()
    prof = cfg["profiles"].get(name)
    if prof is None:
        raise KeyError(name)
    creds = load_credentials().get("profiles", {}).get(name, {})
    return Profile(
        name=name,
        api_url=str(prof.get("api_url") or DEFAULT_API_URL).rstrip("/"),
        agent_name=creds.get("agent_name"),
        agent_token=creds.get("agent_token"),
        owner_token=creds.get("owner_token"),
        user_token=creds.get("user_token"),
        email=creds.get("email"),
    )


def set_profile_credentials(env: str, **values: str) -> None:
    data = load_credentials()
    prof = data.setdefault("profiles", {}).setdefault(env, {})
    prof.update(values)
    save_credentials(data)
