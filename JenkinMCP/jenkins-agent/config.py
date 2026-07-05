import logging
import os
from pathlib import Path
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


@dataclass
class JenkinsConfig:
    url: str = field(default_factory=lambda: os.getenv("JENKINS_URL", ""))
    user: str = field(default_factory=lambda: os.getenv("JENKINS_USER", ""))
    api_token: str = field(default_factory=lambda: os.getenv("JENKINS_API_TOKEN", ""))

    def validate(self) -> list[str]:
        errors = []
        if not self.url:
            errors.append("JENKINS_URL is required")
        if not self.user:
            errors.append("JENKINS_USER is required")
        if not self.api_token:
            errors.append("JENKINS_API_TOKEN is required")
        return errors


@dataclass
class GeminiConfig:
    api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.0-flash"))

    def validate(self) -> list[str]:
        errors = []
        if not self.api_key:
            errors.append("GEMINI_API_KEY is required")
        return errors


@dataclass
class SafetyConfig:
    allowed_jobs: list[str] = field(default_factory=lambda: [
        j.strip() for j in os.getenv("ALLOWED_JOBS", "").split(",") if j.strip()
    ])
    protected_jobs: list[str] = field(default_factory=lambda: [
        j.strip() for j in os.getenv("PROTECTED_JOBS", "").split(",") if j.strip()
    ])
    max_triggers_per_minute: int = field(
        default_factory=lambda: _safe_int(os.getenv("MAX_TRIGGERS_PER_MINUTE", "10"), 10)
    )
    aws_account_id: str = field(
        default_factory=lambda: os.getenv("AWS_ACCOUNT_ID", "")
    )


def _safe_int(value: str, default: int) -> int:
    """Parse an int from an env var, returning *default* on bad input."""
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


@dataclass
class ServerConfig:
    host: str = field(default_factory=lambda: os.getenv("SERVER_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _safe_int(os.getenv("SERVER_PORT", "9001"), 9001))
    transport: str = field(default_factory=lambda: os.getenv("SERVER_TRANSPORT", "stdio"))
    auth_token: str = field(default_factory=lambda: os.getenv("MCP_AUTH_TOKEN", ""))


@dataclass
class AppConfig:
    jenkins: JenkinsConfig = field(default_factory=JenkinsConfig)
    gemini: GeminiConfig = field(default_factory=GeminiConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    server: ServerConfig = field(default_factory=ServerConfig)

    def validate(self) -> list[str]:
        return self.jenkins.validate() + self.gemini.validate()
