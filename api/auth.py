"""Autenticação da API via API Key no header X-API-Key."""

import logging
import os
import secrets
from typing import Literal, NamedTuple, Optional

from fastapi import Header, HTTPException, Query, Request, status

from api.config import settings

logger = logging.getLogger(__name__)

ClientType = Literal["esp32", "dashboard", "visualizador"]


class ClientInfo(NamedTuple):
    """Resultado da autenticação: identifica quem enviou a requisição."""

    client_type: ClientType


def _matches(value: Optional[str], expected: Optional[str]) -> bool:
    return bool(value and expected and secrets.compare_digest(value.encode(), expected.encode()))


def _resolve_client_type(key: str) -> Optional[ClientType]:
    """Mapeia uma chave apresentada para o tipo de cliente correspondente.

    Ordem de verificação:
    1. ``API_KEY_ESP32`` — chave específica da ESP32.
    2. ``API_KEY_DASHBOARD`` — chave específica do dashboard.
    3. ``API_KEY`` legada — aceita como ``"esp32"`` para compatibilidade com
       implantações que ainda não definiram as chaves específicas.

    Retorna ``None`` se a chave não corresponder a nenhuma configurada.
    """
    esp32_key = settings.API_KEY_ESP32
    dashboard_key = settings.API_KEY_DASHBOARD

    if _matches(key, settings.API_KEY_VISUALIZADOR):
        return None

    if _matches(key, esp32_key):
        return None if _matches(key, dashboard_key) else "esp32"

    if _matches(key, dashboard_key):
        return "dashboard"

    # Fallback legado: só é verificado quando as chaves específicas não estão
    # configuradas, evitando que a chave genérica "vaze" para outros tipos.
    if not esp32_key and not dashboard_key and settings.API_KEY:
        if _matches(key, settings.API_KEY):
            return "esp32"

    return None


async def verify_api_key(x_api_key: Optional[str] = Header(None)) -> ClientInfo:
    """Valida ``X-API-Key`` e retorna o tipo de cliente autenticado.

    O header é opcional na assinatura para que a ausência também resulte em 401
    (em vez do 422 padrão do FastAPI), conforme o contrato da API.
    """
    if not x_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key inválida",
        )

    client_type = _resolve_client_type(x_api_key)
    if client_type is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key inválida",
        )

    logger.info("auth OK client_type=%s", client_type)
    return ClientInfo(client_type=client_type)


def _registered_esp32(key: Optional[str], device_id: Optional[str]) -> bool:
    return (
        _matches(key, settings.API_KEY_ESP32)
        and _matches(device_id, settings.ESP32_DEVICE_ID)
        and not _matches(key, settings.API_KEY_DASHBOARD)
        and not _matches(key, settings.API_KEY_VISUALIZADOR)
        and not _matches(key, settings.API_KEY)
    )


async def verify_registered_esp32(
    request: Request,
    x_api_key: Optional[str] = Header(None),
    x_esp32_id: Optional[str] = Header(None),
) -> ClientInfo:
    """Autoriza apenas a credencial dedicada e o ID da única placa cadastrada."""
    if not _registered_esp32(x_api_key, x_esp32_id):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Credencial da ESP32 cadastrada inválida"
        )
    client = ClientInfo("esp32")
    request.state.client_info = client
    return client


async def verify_upload(
    request: Request,
    x_api_key: Optional[str] = Header(None),
    x_esp32_id: Optional[str] = Header(None),
) -> ClientInfo:
    """Autoriza a placa por Wi-Fi ou a credencial exclusiva do visualizador USB."""
    if _matches(x_api_key, settings.API_KEY_VISUALIZADOR):
        if any(
            _matches(x_api_key, key)
            for key in (settings.API_KEY_ESP32, settings.API_KEY_DASHBOARD, settings.API_KEY)
        ):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Use uma chave exclusiva do visualizador")
        client = ClientInfo("visualizador")
    else:
        client = await verify_api_key(x_api_key)
        if client.client_type != "esp32":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Upload exclusivo da ESP32 ou do visualizador")
        if settings.ESP32_DEVICE_ID or os.getenv("RENDER") == "true":
            return await verify_registered_esp32(request, x_api_key, x_esp32_id)
    request.state.client_info = client
    return client


async def verify_sse_token(
    x_api_key: Optional[str] = Header(None),
    token: Optional[str] = Query(None),
) -> ClientInfo:
    """Valida autenticação para SSE: header ``X-API-Key`` ou query param ``token``.

    O query param ``token`` permite que ``EventSource`` do browser se autentique
    sem cabeçalhos customizados. Valida a chave com as mesmas regras do header.
    """
    # Prioriza header; se ausente, usa query param
    key = x_api_key or token
    if not key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key inválida",
        )

    client_type = _resolve_client_type(key)
    if client_type is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API Key inválida",
        )

    logger.info("sse auth OK client_type=%s", client_type)
    return ClientInfo(client_type=client_type)
