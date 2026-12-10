"""Aplicação FastAPI: upload de fotos da ESP32 e healthcheck."""

import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.concurrency import run_in_threadpool

from api.auth import (
    ClientInfo,
    verify_api_key,
    verify_registered_esp32,
    verify_sse_token,
    verify_upload,
)
from api.config import settings
from api.schemas import (
    EanCodigo,
    EstoqueResponse,
    ExclusaoResponse,
    LeituraResponse,
    ProdutoResponse,
    ProdutoSugestao,
    ProdutoUpsert,
    UploadResponse,
)
from api.services.database import ConflitoOperacaoSessao, health_check_db, inicializar_banco, listar_leituras
from api.services.estoque import (
    get_estoque,
    get_produto,
    remover_produto,
    salvar_produto,
)
from api.services.events import eventos, resposta_estoque
from api.services.produto_lookup import buscar_sugestao
from api.services.scanner import processar_upload

logger = logging.getLogger(__name__)


def _rate_limit_key(request: Request) -> str:
    """Chave de rate limit: ``<ip>:<client_type>``.

    Separa os contadores por tipo de cliente, para que o dashboard não consuma
    a cota da ESP32 e vice-versa. Quando a chave ainda não foi resolvida
    (autenticação ainda não ocorreu), usa apenas o IP.
    """
    client_info: ClientInfo | None = getattr(request.state, "client_info", None)
    ip = request.client.host if request.client else "unknown"
    if client_info is not None:
        return f"{ip}:{client_info.client_type}"
    return ip


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.getenv("RENDER") == "true" and not settings.DATABASE_URL:
        raise RuntimeError("Configure DATABASE_URL para usar armazenamento persistente no Render.")
    await run_in_threadpool(inicializar_banco)
    yield


app = FastAPI(title="Despensa API", version="1.0.0", lifespan=lifespan)

# CORS aberto para depuração local (restringir em produção).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

limiter = Limiter(key_func=_rate_limit_key)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(RequestValidationError)
async def validacao_invalida(request: Request, exc: RequestValidationError):
    """EAN inválido no caminho retorna 400; demais validações seguem o padrão (422)."""
    if any(erro.get("loc", ())[:1] == ("path",) for erro in exc.errors()):
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": "Código EAN inválido: use de 8 a 14 dígitos"},
        )
    return await request_validation_exception_handler(request, exc)


@app.post("/upload", response_model=UploadResponse, response_model_exclude_unset=True)
@limiter.limit("10/minute")
async def upload_foto(
    request: Request,
    file: UploadFile = File(...),
    sessao: Optional[str] = Form(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
    operacao: str = Form(default="entrada", pattern=r"^(entrada|retirada)$"),
    client: ClientInfo = Depends(verify_upload),
):
    """Recebe uma imagem JPEG, lê o EAN e atualiza a quantidade no banco.

    Aceita a ESP32 via Wi-Fi e o visualizador USB com credenciais distintas.
    """
    if operacao == "retirada" and not sessao:
        raise HTTPException(422, "Retirada exige sessao")
    logger.info("upload client_type=%s operacao=%s", client.client_type, operacao)

    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Arquivo não é imagem",
        )

    conteudo = await file.read()
    limite_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if len(conteudo) > limite_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Arquivo excede {settings.MAX_UPLOAD_MB}MB",
        )

    try:
        return await processar_upload(conteudo, sessao, operacao)
    except ConflitoOperacaoSessao as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@app.get("/live", include_in_schema=False)
async def live():
    return {"status": "ok"}


@app.get("/health")
async def health():
    """Reporta disponibilidade da API e do banco de dados."""
    db_ok = await run_in_threadpool(health_check_db)
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "disconnected",
    }


@app.get("/estoque", response_model=EstoqueResponse)
@limiter.limit("30/minute")
async def listar_estoque(
    request: Request,
    client: ClientInfo = Depends(verify_api_key),
):
    """Lista todos os produtos do estoque ordenados por nome."""
    request.state.client_info = client
    logger.info("estoque client_type=%s", client.client_type)
    return await run_in_threadpool(get_estoque)


@app.get("/produto/{codigo}", response_model=ProdutoResponse)
@limiter.limit("30/minute")
async def obter_produto(
    request: Request,
    codigo: EanCodigo,
    client: ClientInfo = Depends(verify_api_key),
):
    """Retorna detalhes de um produto específico pelo código EAN."""
    request.state.client_info = client
    logger.info("get_produto codigo=%s client_type=%s", codigo, client.client_type)
    produto = await run_in_threadpool(get_produto, codigo)
    if not produto:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Produto não encontrado")
    return produto


async def verify_dashboard(request: Request, client: ClientInfo = Depends(verify_api_key)) -> ClientInfo:
    legado = not (settings.API_KEY_ESP32 or settings.API_KEY_DASHBOARD)
    if client.client_type != "dashboard" and not legado:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Este endpoint é exclusivo do dashboard")
    request.state.client_info = client
    return client


@app.get("/produto/{codigo}/sugestao", response_model=ProdutoSugestao, response_model_exclude_none=True)
@limiter.limit("15/minute")
async def sugerir_produto(request: Request, codigo: EanCodigo, client: ClientInfo = Depends(verify_dashboard)):
    return await buscar_sugestao(codigo)


@app.get("/produto/{codigo}/identificar-ia", response_model=ProdutoSugestao, response_model_exclude_none=True)
@limiter.limit("6/minute")
async def identificar_produto(request: Request, codigo: EanCodigo, client: ClientInfo = Depends(verify_dashboard)):
    return await buscar_sugestao(codigo, usar_ia=True)


@app.get("/leituras", response_model=list[LeituraResponse])
@limiter.limit("30/minute")
async def obter_leituras(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    client: ClientInfo = Depends(verify_dashboard),
):
    return await run_in_threadpool(listar_leituras, limit, offset)


async def verify_dashboard_writer(
    request: Request, client: ClientInfo = Depends(verify_api_key)
) -> ClientInfo:
    if client.client_type != "dashboard":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Este endpoint é exclusivo do dashboard")
    request.state.client_info = client
    return client


@app.put(
    "/produto/{codigo}",
    response_model=ProdutoResponse,
    dependencies=[Depends(verify_registered_esp32)],
)
@app.post(
    "/produto/{codigo}",
    response_model=ProdutoResponse,
    dependencies=[Depends(verify_dashboard_writer)],
)
@limiter.limit("30/minute")
async def cadastrar_produto(
    request: Request,
    codigo: EanCodigo,
    dados: ProdutoUpsert,
):
    """Cadastra ou atualiza produto via PUT da placa ou POST do dashboard."""
    logger.info(
        "salvar_produto codigo=%s client_type=%s", codigo, request.state.client_info.client_type
    )
    return await run_in_threadpool(salvar_produto, codigo, dados)


@app.delete("/produto/{codigo}", response_model=ExclusaoResponse)
@limiter.limit("30/minute")
async def excluir_produto(
    request: Request,
    codigo: EanCodigo,
    client: ClientInfo = Depends(verify_dashboard_writer),
):
    """Exclui o produto do estoque com a chave específica do dashboard."""
    if not await run_in_threadpool(remover_produto, codigo):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Produto não encontrado")
    return ExclusaoResponse(codigo=codigo)


@app.get("/events/estoque")
async def stream_estoque(
    request: Request,
    client: ClientInfo = Depends(verify_sse_token),
):
    """SSE: envia ``estoque-update`` quando a quantidade de um produto muda.

    As abas do dashboard compartilham o IP do proxy e têm até oito conexões.
    Outros clientes têm uma vaga por IP. Fechar a conexão libera a vaga.

    Autenticação via header ``X-API-Key`` ou query param ``token`` (para EventSource no browser).
    """
    request.state.client_info = client
    logger.info("sse_connect client_type=%s", client.client_type)

    ip = request.client.host if request.client else "unknown"
    cliente = f"{client.client_type}:{ip}"
    limite = 8 if client.client_type == "dashboard" else 1
    if not eventos.pode_conectar(cliente, limite):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Limite de conexão SSE atingido para este cliente",
        )

    eventos.registrar_conexao(cliente)
    try:
        return resposta_estoque(cliente)
    except Exception:
        eventos.remover_conexao(cliente)
        raise


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "api.main:app",
        host=settings.HOST,
        port=settings.PORT,
        log_level=settings.LOG_LEVEL.lower(),
    )
