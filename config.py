from dataclasses import dataclass
from pathlib import Path
import os


class ConfigError(ValueError):
    pass


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    polymarket_poll_interval_seconds: float
    polymarket_activity_limit: int
    telegram_poll_timeout: int
    state_file: Path

    @classmethod
    def from_env(cls, env_file: str = ".env") -> "Config":
        load_dotenv(Path(env_file))

        token = _require_env("TELEGRAM_BOT_TOKEN")
        poll_interval = _parse_positive_float("POLYMARKET_POLL_INTERVAL_SECONDS")
        activity_limit = _parse_positive_int("POLYMARKET_ACTIVITY_LIMIT")
        telegram_poll_timeout = _parse_positive_int("TELEGRAM_POLL_TIMEOUT")
        state_file = Path(_require_env("STATE_FILE")).expanduser()

        return cls(
            telegram_bot_token=token,
            polymarket_poll_interval_seconds=poll_interval,
            polymarket_activity_limit=activity_limit,
            telegram_poll_timeout=telegram_poll_timeout,
            state_file=state_file,
        )


def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError("Missing required environment variable: {0}".format(name))
    return value


def _parse_positive_int(name: str) -> int:
    raw = _require_env(name)
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError("{0} must be an integer".format(name)) from exc
    if value <= 0:
        raise ConfigError("{0} must be greater than 0".format(name))
    return value


def _parse_positive_float(name: str) -> float:
    raw = _require_env(name)
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError("{0} must be a number".format(name)) from exc
    if value <= 0:
        raise ConfigError("{0} must be greater than 0".format(name))
    return value
