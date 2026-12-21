"""Settings, all read from environment variables (see .env.example)."""
import os
from functools import lru_cache
from pathlib import Path


def _int(name, default):
    return int(os.getenv(name, default))


def _secret(name, default_file):
    """A secret comes from NAME, or else from the file named by NAME_FILE (Docker secrets style)."""
    value = os.getenv(name)
    if value:
        return value
    path = Path(os.getenv(f"{name}_FILE", default_file))
    if path.is_file():
        return path.read_text().strip()
    raise RuntimeError(f"Set {name} (or {name}_FILE). See .env.example.")


class Settings:
    def __init__(self):
        self.database_url = os.getenv("DATABASE_URL", "postgresql+asyncpg://chat:chat@localhost:5432/chat")
        self.redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.jwt_secret = _secret("JWT_SECRET", "/run/secrets-data/jwt_secret")
        if len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must be at least 32 characters.")
        self.admin_email = os.getenv("ADMIN_EMAIL", "admin@example.com").lower()
        self.admin_password = os.getenv("ADMIN_PASSWORD", "admin12345")
        self.agent_password = os.getenv("AGENT_PASSWORD", "agent12345")
        self.demo_origin = os.getenv("DEMO_ORIGIN", "http://localhost:8001")
        self.demo_widget_key = os.getenv("DEMO_WIDGET_KEY", "demo-site-widget-key")
        self.public_api_url = os.getenv("PUBLIC_API_URL", "http://localhost:8000").rstrip("/")
        self.demo_url = os.getenv("DEMO_URL", self.demo_origin).rstrip("/")
        # Rate limits. Raise them for a load test that runs every visitor from one IP address.
        self.rate_login_per_min = _int("RATE_LOGIN_PER_MIN", 20)
        self.rate_sessions_per_min = _int("RATE_SESSIONS_PER_MIN", 10)
        self.rate_messages_per_10s = _int("RATE_MESSAGES_PER_10S", 20)
        self.pool_size = _int("DB_POOL_SIZE", 20)
        self.smtp_host = os.getenv("SMTP_HOST", "localhost")
        self.smtp_port = _int("SMTP_PORT", 1025)
        self.smtp_user = os.getenv("SMTP_USER", "")
        self.smtp_password = os.getenv("SMTP_PASSWORD", "")
        self.mail_from = os.getenv("MAIL_FROM", "support@livechat.local")
        self.instance = os.getenv("INSTANCE_NAME", os.getenv("HOSTNAME", "local"))


@lru_cache
def settings() -> Settings:
    return Settings()
