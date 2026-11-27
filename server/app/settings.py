"""Runtime configuration, read from the environment and the repo-root .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Upstream (Meta Model API)
    meta_api_key: SecretStr = SecretStr("")
    meta_base_url: str = "https://api.meta.ai/v1"
    ember_model: str = "muse-ember-1.0"
    escalation_model: str = "muse-spark-1.3"
    escalation_strategy: Literal["model", "ember_retry"] = "model"
    counterfactual_model: str = ""
    upstream_timeout_seconds: float = 60.0
    upstream_max_retries: int = 3

    # Budget
    budget_limit_usd: float = 10.0
    budget_warn_fraction: float = 0.8
    dev_spend_limit_usd: float = 2.0
    # Output tokens assumed by the pre-flight estimate when the client sets no max_tokens.
    # The router also sends this as max_tokens upstream, so the estimate is a true upper bound.
    default_max_tokens: int = 4096

    # Access
    router_api_keys: SecretStr = SecretStr("")
    admin_token: SecretStr = SecretStr("")
    rate_limit_per_minute: int = 60
    max_body_bytes: int = 1_048_576
    dashboard_origin: str = ""

    # Demo mode: simulated upstream (no network, no spend) + its own database.
    demo_mode: bool = False

    # Storage / behaviour
    database_url: str = ""
    auto_migrate: bool = True
    app_env: Literal["development", "production", "test"] = "development"
    self_grade_threshold: float = Field(0.7, ge=0, le=1)
    verifier_reasoning_effort: str = "low"
    cache_ttl_seconds: int = 86400
    pricing_path: str = ""

    @property
    def router_keys(self) -> list[str]:
        raw = self.router_api_keys.get_secret_value()
        return [k.strip() for k in raw.split(",") if k.strip()]

    @property
    def spend_limit_usd(self) -> float:
        if self.app_env == "development":
            return min(self.budget_limit_usd, self.dev_spend_limit_usd)
        return self.budget_limit_usd

    @property
    def escalation_target(self) -> str:
        """Model that handles escalations: Ember itself under the ember_retry strategy."""
        return self.ember_model if self.escalation_strategy == "ember_retry" else self.escalation_model

    @property
    def counterfactual(self) -> str:
        return self.counterfactual_model or self.escalation_model

    @property
    def configured_models(self) -> list[str]:
        return sorted({self.ember_model, self.escalation_target, self.counterfactual, self.escalation_model})

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        name = "demo.db" if self.demo_mode else "router.db"
        return f"sqlite:///{(REPO_ROOT / 'data' / name).as_posix()}"

    @property
    def pricing_file(self) -> Path:
        return Path(self.pricing_path) if self.pricing_path else REPO_ROOT / "config" / "pricing.yaml"


@lru_cache
def get_settings() -> Settings:
    return Settings()
