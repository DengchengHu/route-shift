"""Read desktop experiment settings from the project .env and process environment."""

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import dotenv_values

from .backend import ROUND_LIMIT


PROJECT_ENV = Path(__file__).resolve().parents[1] / ".env"


@dataclass(frozen=True)
class FrontendSettings:
    max_rounds: int
    default_rounds: int
    proposal_source: str


def project_values(*keys: str) -> dict[str, str]:
    file_values = dotenv_values(PROJECT_ENV)
    return {key: (os.environ.get(key, file_values.get(key)) or "").strip() for key in keys}


def budget_value(key: str, value: str, default: int) -> int:
    if not value:
        return default
    try:
        rounds = int(value)
    except ValueError:
        raise ValueError(f"{key} 必须是 1 到 {ROUND_LIMIT} 的整数。") from None
    if not 1 <= rounds <= ROUND_LIMIT:
        raise ValueError(f"{key} 必须是 1 到 {ROUND_LIMIT} 的整数。")
    return rounds


def load_frontend_settings() -> FrontendSettings:
    max_key = "ROUTESHIFT_MAX_ROUNDS"
    default_key = "ROUTESHIFT_DEFAULT_ROUNDS"
    source_key = "ROUTESHIFT_PROPOSAL_SOURCE"
    values = project_values(max_key, default_key, source_key)
    maximum = budget_value(max_key, values[max_key], ROUND_LIMIT)
    default = budget_value(default_key, values[default_key], 4)
    source = values[source_key].lower() or "scripted"
    if source not in {"scripted", "agent"}:
        raise ValueError(f"{source_key} 必须是 scripted 或 agent。")
    return FrontendSettings(maximum, min(default, maximum), source)
