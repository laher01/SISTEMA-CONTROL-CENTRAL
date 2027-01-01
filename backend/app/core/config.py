from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="FC_", extra="ignore")

    database_url: str = "postgresql+psycopg://fact:fact@localhost:5432/fact_central"
    storage_dir: Path = Path("./storage")
    tenant_default: str = "default"
    tenant_domain: str = ""
    tenant_default_url: str = ""
    demo_signup_key: str | None = None
    zona_horaria: str = "America/Lima"
    dia_limite_expediente: int = 7
    umbral_bancarizacion_pen: Decimal = Decimal("2000")
    umbral_bancarizacion_usd: Decimal = Decimal("500")
    max_upload_mb: int = 20
    max_extracted_chars: int = 200_000
    max_ocr_pdf_pages: int = 50
    tenant_ruc: str | None = None
    procesamiento_automatico: bool = True
    confianza_minima_clasificacion: float = 0.80
    confianza_minima_expediente: float = 0.75
    cors_origins: list[str] = []
    session_cookie_name: str = "factcentral_session"
    session_hours: int = 12
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    correo_token_encryption_key: str | None = None
    correo_google_worker_enabled: bool = False
    correo_google_interval_seconds: int = 300
    google_oauth_redirect_uri: str | None = None
    microsoft_oauth_client_id: str | None = None
    microsoft_oauth_redirect_uri: str | None = None
    consultas_empresas_encryption_key: str | None = None
    consulta_coactiva_token: str | None = None
    nexus_ruc_url_template: str | None = None
    nexus_ruc_token: str | None = None
    nexus_search_url: str | None = None
    nexus_search_token: str | None = None
    nexus_external_timeout_seconds: int = 10
    nexus_llm_url: str | None = None
    nexus_llm_token: str | None = None
    nexus_llm_model: str | None = None
    nexus_llm_timeout_seconds: int = 30
    nexus_llm_permitir_texto: bool = False
    nexus_llm_max_output_tokens: int = 600
    nexus_llm_max_input_bytes: int = 16000
    nexus_llm_max_intentos_dia: int = 100
    nexus_llm_max_intentos_tenant_dia: int = 20
    nexus_knowledge_enabled: bool = True
    nexus_history_messages: int = 10
    nexus_context_max_chars: int = 14_000

    def hoy(self) -> date:
        return datetime.now(ZoneInfo(self.zona_horaria)).date()


@lru_cache
def get_settings() -> Settings:
    return Settings()
