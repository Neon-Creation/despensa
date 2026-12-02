"""Configuração dos testes da API (banco isolado e cliente HTTP)."""

import itertools
import os
import sys
from pathlib import Path

import httpx
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

os.environ["API_KEY"] = "chave-teste-123"
os.environ["API_KEY_ESP32"] = "chave-teste-123"
os.environ["API_KEY_DASHBOARD"] = "chave-dashboard-teste"
os.environ["COSMOS_API_TOKEN"] = ""
os.environ["GROQ_API_KEY"] = ""

from api.config import settings  # noqa: E402

# Força chaves de teste para autenticação (sobrescreve valores do .env)
settings.API_KEY_ESP32 = "chave-teste-123"
settings.API_KEY_DASHBOARD = "chave-dashboard-teste"

from fastapi.testclient import TestClient  # noqa: E402

from api.main import app  # noqa: E402
from api.services import produto_lookup  # noqa: E402
from api.services.database import upsert_produto  # noqa: E402


@pytest.fixture(autouse=True)
def banco_limpo(tmp_path_factory, monkeypatch):
    """Cria um banco sintético por teste, com o código da imagem de exemplo."""
    monkeypatch.setattr(settings, "DATABASE_PATH", str(tmp_path_factory.mktemp("banco-api") / "despensa.db"))
    upsert_produto("7891079013373", "Macarrão instantâneo", quantidade=1)


@pytest.fixture(autouse=True)
def catalogos_isolados(monkeypatch):
    monkeypatch.setattr(settings, "PRODUTO_LOOKUP_ATIVO", True)
    monkeypatch.setattr(settings, "PRODUTO_LOOKUP_GROQ", True)
    monkeypatch.setattr(settings, "PRODUTO_LOOKUP_TIMEOUT_S", 12.0)
    transporte = httpx.MockTransport(lambda request: httpx.Response(404))
    monkeypatch.setattr(
        produto_lookup, "AsyncClient",
        lambda **kwargs: httpx.AsyncClient(transport=transporte, **kwargs),
    )


_ips = itertools.count(1)


@pytest.fixture
def client():
    """Cliente HTTP com IP único por teste, isolando o contador de rate limit."""
    return TestClient(app, client=(f"10.0.0.{next(_ips)}", 50000))
