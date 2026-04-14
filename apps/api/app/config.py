from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


def _load_env_files() -> None:
    candidates = [
        Path.cwd() / ".env",
        Path.cwd() / "apps" / "api" / ".env",
        Path(__file__).resolve().parents[1] / ".env",
        Path(__file__).resolve().parents[3] / ".env",
    ]
    for candidate in candidates:
        if candidate.exists():
            load_dotenv(candidate, override=False)


def _split_csv(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


def _normalize_model_name(value: str, default: str) -> str:
    candidate = value.strip() or default
    aliases = {
        "gpt-5.4-mini": "gpt-5-mini",
        "gpt-5.4": "gpt-5.1",
    }
    return aliases.get(candidate, candidate)


@dataclass(slots=True)
class Settings:
    app_name: str = "Autonomous Cloud Platform API"
    auth_mode: str = "demo"
    oidc_issuer_url: str = ""
    oidc_audience: str = ""
    oidc_default_role: str = "viewer"
    oidc_allowed_domains: list[str] = field(default_factory=list)
    oidc_admin_emails: list[str] = field(default_factory=list)
    oidc_architect_emails: list[str] = field(default_factory=list)
    oidc_reviewer_emails: list[str] = field(default_factory=list)
    database_url: str = ""
    redis_url: str = ""
    allow_remote_repo_clone: bool = True
    allow_cloud_mutation: bool = False
    deployment_provider: str = "aws"
    deployment_workdir: str = ""
    aws_assume_role_duration_seconds: int = 900
    aws_profile_name: str = ""
    aws_default_region: str = "us-east-1"
    session_store_backend: str = "auto"
    knowledge_backend: str = "auto"
    bootstrap_knowledge_on_startup: bool = True
    ai_provider: str = "heuristic"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-5-mini"
    openai_timeout_seconds: float = 30.0
    embedding_provider: str = "auto"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 8
    embedding_timeout_seconds: float = 20.0
    openai_voice_transcribe_model: str = "gpt-4o-mini-transcribe"
    openai_voice_tts_model: str = "gpt-4o-mini-tts"
    openai_voice: str = "alloy"

    @classmethod
    def from_env(cls) -> "Settings":
        _load_env_files()
        defaults = cls()
        return cls(
            app_name=os.getenv("APP_NAME", defaults.app_name),
            auth_mode=os.getenv("AUTH_MODE", defaults.auth_mode).strip().lower(),
            oidc_issuer_url=os.getenv("OIDC_ISSUER_URL", defaults.oidc_issuer_url).strip(),
            oidc_audience=os.getenv("OIDC_AUDIENCE", defaults.oidc_audience).strip(),
            oidc_default_role=os.getenv("OIDC_DEFAULT_ROLE", defaults.oidc_default_role).strip().lower(),
            oidc_allowed_domains=_split_csv(os.getenv("OIDC_ALLOWED_DOMAINS", "")),
            oidc_admin_emails=_split_csv(os.getenv("OIDC_ADMIN_EMAILS", "")),
            oidc_architect_emails=_split_csv(os.getenv("OIDC_ARCHITECT_EMAILS", "")),
            oidc_reviewer_emails=_split_csv(os.getenv("OIDC_REVIEWER_EMAILS", "")),
            database_url=os.getenv("DATABASE_URL", defaults.database_url),
            redis_url=os.getenv("REDIS_URL", defaults.redis_url),
            allow_remote_repo_clone=os.getenv("ALLOW_REMOTE_REPO_CLONE", "true").lower() == "true",
            allow_cloud_mutation=os.getenv("ALLOW_CLOUD_MUTATION", "false").lower() == "true",
            deployment_provider=os.getenv("DEPLOYMENT_PROVIDER", defaults.deployment_provider).strip().lower(),
            deployment_workdir=os.getenv("DEPLOYMENT_WORKDIR", defaults.deployment_workdir).strip(),
            aws_assume_role_duration_seconds=int(
                os.getenv("AWS_ASSUME_ROLE_DURATION_SECONDS", str(defaults.aws_assume_role_duration_seconds))
            ),
            aws_profile_name=os.getenv("AWS_PROFILE_NAME", defaults.aws_profile_name),
            aws_default_region=os.getenv("AWS_DEFAULT_REGION", defaults.aws_default_region),
            session_store_backend=os.getenv("SESSION_STORE_BACKEND", defaults.session_store_backend).strip().lower(),
            knowledge_backend=os.getenv("KNOWLEDGE_BACKEND", defaults.knowledge_backend).strip().lower(),
            bootstrap_knowledge_on_startup=os.getenv("BOOTSTRAP_KNOWLEDGE_ON_STARTUP", "true").lower() == "true",
            ai_provider=os.getenv("AI_PROVIDER", defaults.ai_provider).strip().lower(),
            openai_api_key=os.getenv("OPENAI_API_KEY", defaults.openai_api_key),
            openai_base_url=os.getenv("OPENAI_BASE_URL", defaults.openai_base_url).rstrip("/"),
            openai_model=_normalize_model_name(os.getenv("OPENAI_MODEL", defaults.openai_model), defaults.openai_model),
            openai_timeout_seconds=float(os.getenv("OPENAI_TIMEOUT_SECONDS", str(defaults.openai_timeout_seconds))),
            embedding_provider=os.getenv("EMBEDDING_PROVIDER", defaults.embedding_provider).strip().lower(),
            embedding_model=os.getenv("EMBEDDING_MODEL", defaults.embedding_model),
            embedding_dimensions=int(os.getenv("EMBEDDING_DIMENSIONS", str(defaults.embedding_dimensions))),
            embedding_timeout_seconds=float(os.getenv("EMBEDDING_TIMEOUT_SECONDS", str(defaults.embedding_timeout_seconds))),
            openai_voice_transcribe_model=os.getenv("OPENAI_VOICE_TRANSCRIBE_MODEL", defaults.openai_voice_transcribe_model),
            openai_voice_tts_model=os.getenv("OPENAI_VOICE_TTS_MODEL", defaults.openai_voice_tts_model),
            openai_voice=os.getenv("OPENAI_VOICE", defaults.openai_voice),
        )


