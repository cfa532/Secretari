"""Validated backend settings; credentials come only from the process environment."""

import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

SERVER_DIR = Path(__file__).resolve().parent
BASE_ROUTE = "/secretari"
MAX_TOKEN = {"gpt-4o": 8192, "gpt-4": 4096, "gpt-4-turbo": 8192, "gpt-3.5-turbo": 4096}


def load_settings() -> dict[str, str]:
    settings_path = Path(os.environ.get("SETTINGS_FILE", str(SERVER_DIR / ".env"))).expanduser()
    settings = {
        name: value for name, value in dotenv_values(settings_path).items()
        if value is not None and name not in {"OPENAI_API_KEY", "OPENAI_KEYS", "JWT_SECRET_KEY"}
    }
    settings.update(os.environ)
    return settings


def required_secret(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"Set {name} in the server process environment; .env credentials are ignored.")
    return value


def require_openai_api_key() -> str:
    return required_secret("OPENAI_API_KEY")


def number(values: dict[str, str], name: str, default: str, minimum: float = 0) -> float:
    try:
        value = float(values.get(name, default))
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"{name} must be finite and at least {minimum}")
    return value


@dataclass(frozen=True)
class Settings:
    openai_api_key: str = field(repr=False)
    jwt_secret_key: str = field(repr=False)
    model: str
    reasoning_effort: str | None
    model_config_revision: int
    maintenance: bool
    signup_bonus: float
    cost_efficiency: float
    products: dict
    notice: str
    leither_port: int | None
    usage_path: Path
    key_label: str
    store_client_ip: bool
    refresh_seconds: float
    monthly_limit: float
    minimum_balance: float

    @classmethod
    def load(cls):
        values = load_settings()
        key = require_openai_api_key()
        signing_key = required_secret("JWT_SECRET_KEY")
        if len(signing_key) < 32:
            raise ValueError("JWT_SECRET_KEY must contain at least 32 characters")
        try:
            products = json.loads(values["SECRETARI_PRODUCT_ID_IOS"])
            prices = products["ver0"]["productIDs"]
            if not isinstance(prices, dict) or not prices:
                raise ValueError
            for price in prices.values():
                if not math.isfinite(float(price)) or float(price) < 0:
                    raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ValueError("SECRETARI_PRODUCT_ID_IOS must contain ver0.productIDs and non-negative prices") from None
        port = values.get("LEITHER_PORT", "").strip()
        try:
            port = int(port) if port and port.lower() != "auto" else None
            if port is not None and not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            raise ValueError("LEITHER_PORT must be auto or a port between 1 and 65535") from None
        # A running process cannot observe edits to its parent's environment.
        # This non-secret file is reread and may override the startup model.
        configured_path = os.environ.get("MODEL_CONFIG_FILE")
        model_path = Path(configured_path or SERVER_DIR / ".env").expanduser()
        if configured_path and not model_path.is_file():
            raise ValueError("MODEL_CONFIG_FILE does not exist")
        live_values = dotenv_values(model_path)
        if configured_path and "CURRENT_LLM_MODEL" not in live_values:
            raise ValueError("MODEL_CONFIG_FILE must contain CURRENT_LLM_MODEL")
        raw_model = live_values.get("CURRENT_LLM_MODEL") if "CURRENT_LLM_MODEL" in live_values else values.get("CURRENT_LLM_MODEL", "gpt-6.2-sol")
        model = (raw_model or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,150}", model):
            raise ValueError("CURRENT_LLM_MODEL must be a valid model identifier")
        effort = live_values.get("LLM_REASONING_EFFORT", values.get("LLM_REASONING_EFFORT", "medium"))
        if effort not in {"none", "minimal", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("LLM_REASONING_EFFORT is invalid")
        return cls(
            openai_api_key=key, jwt_secret_key=signing_key, model=model, reasoning_effort=effort,
            model_config_revision=model_path.stat().st_mtime_ns if model_path.is_file() else 0,
            maintenance=values.get("SERVER_MAINTENANCE", values.get("SERVER_MAINTENCE", "false")).lower() == "true",
            signup_bonus=number(values, "SIGNUP_BONUS", "0.2"),
            cost_efficiency=number(values, "COST_EFFICIENCY", "1.5", 0.000001),
            products=products, notice=values.get("NOTICE", ""), leither_port=port,
            usage_path=Path(values.get("USAGE_DATABASE", str(SERVER_DIR / ".data" / "usage.sqlite3"))).expanduser().resolve(),
            key_label=values.get("OPENAI_KEY_LABEL", "secretari-server"),
            store_client_ip=values.get("USAGE_STORE_CLIENT_IP", "false").lower() == "true",
            refresh_seconds=number(values, "SETTINGS_REFRESH_SECONDS", "300", 1),
            monthly_limit=number(values, "MONTHLY_USAGE_LIMIT", "15"),
            minimum_balance=number(values, "MINIMUM_BALANCE", "0.1"),
        )
