"""Configurações da API, carregadas de variáveis de ambiente e do .env da raiz."""

from pathlib import Path
from typing import Optional

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# __file__ = <raiz>/api/config.py -> parent.parent = <raiz>
CAMINHO_ENV = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    """Parâmetros de execução da API.

    Chaves de API por cliente
    -------------------------
    Use chaves distintas para ESP32, dashboard e visualizador.
    Cada chave identifica o tipo de cliente nas respostas de autenticação e nos
    logs, e separa os contadores de rate limit por tipo.

    ``API_KEY`` permanece como fallback de compatibilidade: se as chaves
    específicas não estiverem definidas, qualquer requisição que a apresente é
    autenticada como ``esp32`` nas rotas legadas. O PUT exige a chave dedicada
    e o identificador da placa cadastrada.

    Gere chaves específicas distintas com ``openssl rand -hex 32`` e
    configure-as no ``.env`` ou no ambiente do container.
    """

    # Chave legada — usada como fallback quando as específicas não estão definidas.
    API_KEY: str = ""

    # Chaves específicas por cliente (None = não configurada).
    API_KEY_ESP32: Optional[str] = None
    API_KEY_DASHBOARD: Optional[str] = None
    API_KEY_VISUALIZADOR: Optional[str] = None
    ESP32_DEVICE_ID: str = Field(default="", pattern=r"^(?:[0-9A-F]{12})?$")

    DATABASE_PATH: str = "/data/despensa.db"
    DATABASE_URL: Optional[SecretStr] = None
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    MAX_UPLOAD_MB: int = 5
    COSMOS_API_TOKEN: Optional[SecretStr] = None
    COSMOS_USER_AGENT: Optional[str] = None
    GROQ_API_KEY: Optional[SecretStr] = None
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_API_URL: str = "https://api.groq.com/openai/v1/chat/completions"

    PRODUTO_LOOKUP_ATIVO: bool = True
    PRODUTO_LOOKUP_GROQ: bool = True
    PRODUTO_LOOKUP_TIMEOUT_S: float = Field(default=12.0, gt=0)

    model_config = SettingsConfigDict(
        env_file=str(CAMINHO_ENV),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
