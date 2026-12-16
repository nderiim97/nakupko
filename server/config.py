"""Runtime configuration for the Nakupko store server.

Every value can be supplied through environment variables so the same code
runs locally (SQLite) and in production (Postgres, Stripe, SMTP).
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).resolve().parent

try:  # Load .env for local development; production uses real env vars.
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:  # pragma: no cover - optional dependency
    pass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _database_url() -> str:
    """Return a SQLAlchemy URL that uses the installed psycopg 3 driver."""
    url = os.getenv(
        "DATABASE_URL",
        "sqlite:///" + (DATA_DIR / "nakupko.db").as_posix(),
    )
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Settings:
    def __init__(self) -> None:
        self.app_name: str = "Nakupko"
        self.environment: str = os.getenv("APP_ENV", "development")

        # Security -------------------------------------------------------------
        self.secret_key: str = os.getenv("SECRET_KEY", "dev-only-change-me")
        self.session_days: int = int(os.getenv("SESSION_DAYS", "7"))
        # Render (and most hosts) put the visitor IP in X-Forwarded-For.
        self.trust_proxy: bool = _bool(
            os.getenv("TRUST_PROXY"), default=self.environment == "production"
        )

        # Database -------------------------------------------------------------
        self.database_url: str = _database_url()

        # Admin bootstrap ------------------------------------------------------
        self.admin_email: str = os.getenv("ADMIN_EMAIL", "admin@nakupko.local")
        self.admin_password: str = os.getenv("ADMIN_PASSWORD", "12345678")

        # Public URLs ----------------------------------------------------------
        self.public_base_url: str = os.getenv(
            "PUBLIC_BASE_URL", "http://127.0.0.1:8000"
        ).rstrip("/")
        self.allowed_origins: list[str] = [
            origin.strip()
            for origin in os.getenv(
                "ALLOWED_ORIGINS",
                "http://127.0.0.1:8000,http://localhost:8000",
            ).split(",")
            if origin.strip()
        ]

        # Stripe ---------------------------------------------------------------
        self.stripe_secret_key: str = os.getenv("STRIPE_SECRET_KEY", "")
        self.stripe_webhook_secret: str = os.getenv("STRIPE_WEBHOOK_SECRET", "")
        self.stripe_currency: str = os.getenv("STRIPE_CURRENCY", "eur")

        # Store / email --------------------------------------------------------
        self.store_name: str = os.getenv("STORE_NAME", "Nakupko")
        self.store_email: str = os.getenv("STORE_EMAIL", "narocila@nakupko.local")
        self.store_phone: str = os.getenv("STORE_PHONE", "+386 1 000 00 00")
        self.store_address: str = os.getenv(
            "STORE_ADDRESS", "Tržaška cesta 1, 1000 Ljubljana"
        )
        self.store_vat: str = os.getenv("STORE_VAT", "SI00000000")
        self.store_iban: str = os.getenv("STORE_IBAN", "")

        self.smtp_host: str = os.getenv("SMTP_HOST", "")
        self.smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user: str = os.getenv("SMTP_USER", "")
        self.smtp_password: str = os.getenv("SMTP_PASSWORD", "")
        self.smtp_tls: bool = _bool(os.getenv("SMTP_TLS"), True)

        # Shipping -------------------------------------------------------------
        self.free_shipping_threshold: float = float(
            os.getenv("FREE_SHIPPING_THRESHOLD", "50")
        )
        self.standard_shipping: float = float(os.getenv("STANDARD_SHIPPING", "3.99"))
        self.express_shipping: float = float(os.getenv("EXPRESS_SHIPPING", "6.99"))
        self.cod_fee: float = float(os.getenv("COD_FEE", "1.50"))

    @property
    def stripe_enabled(self) -> bool:
        return bool(self.stripe_secret_key)

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host)

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    def security_warnings(self) -> list[str]:
        """Return human-readable warnings about unsafe production config."""
        warnings: list[str] = []
        if self.secret_key == "dev-only-change-me":
            warnings.append("SECRET_KEY is the default development value.")
        if self.admin_password == "12345678":
            warnings.append("ADMIN_PASSWORD is the default demo value.")
        if self.public_base_url.startswith("http://") and self.is_production:
            warnings.append("PUBLIC_BASE_URL should use https:// in production.")
        if "localhost" in ",".join(self.allowed_origins) and self.is_production:
            warnings.append("ALLOWED_ORIGINS still contains localhost in production.")
        if not self.stripe_enabled and self.is_production:
            warnings.append("STRIPE_SECRET_KEY is empty (card payments disabled).")
        if not self.email_enabled and self.is_production:
            warnings.append("SMTP_HOST is empty (order e-mails will only be logged).")
        return warnings


settings = Settings()
