"""Modelos Pydantic da API."""

from datetime import datetime
from typing import Annotated, List, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

# EAN-8, UPC-A/EAN-13 e EAN-14: de 8 a 14 dígitos numéricos.
EAN_PATTERN = r"^[0-9]{8,14}$"
EanCodigo = Annotated[str, Field(pattern=EAN_PATTERN)]
OrigemProduto = Literal["Open Food Facts", "UPCitemdb", "Cosmos", "Groq", "manual"]
MotivoLeitura = Literal["nao_cadastrado", "retirada_nao_cadastrado", "estoque_zerado", "sem_codigo", "ambiguo", "nao_suportado", "imagem_invalida", "erro_leitura"]
StatusSugestao = Literal["encontrado", "nao_encontrado", "erro", "invalido", "indisponivel"]


def url_publica(valor: Optional[str]) -> Optional[str]:
    """Aceita URLs HTTP(S) absolutas para exibição no dashboard."""
    if not valor or any(ord(caractere) <= 32 for caractere in valor):
        return None
    try:
        url = urlsplit(valor)
        if url.scheme in ("http", "https") and url.hostname and not (url.username or url.password):
            return valor
    except ValueError:
        pass
    return None


class UploadResponse(BaseModel):
    """Resultado do processamento de uma foto enviada pela ESP32."""

    lido: bool
    codigo: Optional[str] = None
    produto: Optional[str] = None
    acao: Optional[str] = None  # "contado" | "retirado" | "erro"
    quantidade: Optional[int] = None
    mensagem: Optional[str] = None
    motivo: Optional[MotivoLeitura] = None
    origem: Optional[str] = None


class ExclusaoResponse(BaseModel):
    codigo: EanCodigo
    excluido: bool = True


class ProdutoUpsert(BaseModel):
    """Dados para cadastrar ou atualizar um produto pelo EAN (via PUT)."""

    nome: str = Field(..., min_length=1, max_length=200)
    marca: Optional[str] = Field(default=None, max_length=200)
    conteudo: Optional[str] = Field(default=None, max_length=200)
    foto_url: Optional[str] = Field(default=None, max_length=500)
    quantidade: Optional[int] = Field(default=None, ge=0)
    origem: Optional[OrigemProduto] = None

    @field_validator("nome")
    @classmethod
    def validar_nome(cls, valor: str) -> str:
        valor = valor.strip()
        if not valor:
            raise ValueError("O nome não pode ficar vazio")
        return valor

    @field_validator("marca", "conteudo")
    @classmethod
    def limpar_texto(cls, valor: Optional[str]) -> Optional[str]:
        return valor.strip() if valor else valor

    @field_validator("foto_url")
    @classmethod
    def validar_foto_url(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None or not valor.strip():
            return None
        if not url_publica(valor.strip()):
            raise ValueError("Use uma URL HTTP ou HTTPS para a foto")
        return valor.strip()


class ProdutoResponse(BaseModel):
    """Dados de um produto no estoque."""

    codigo: EanCodigo
    nome: str
    marca: Optional[str] = None
    conteudo: Optional[str] = None
    quantidade: int
    foto_url: Optional[str] = None
    origem: Optional[str] = None


class EstoqueResponse(BaseModel):
    """Lista completa de produtos do estoque.

    ``total`` é a quantidade de produtos únicos (linhas distintas por EAN),
    não a soma dos valores de ``quantidade``.
    """

    produtos: List[ProdutoResponse]
    total: int = Field(..., description="Número de produtos únicos cadastrados")


class LeituraResponse(BaseModel):
    id: int
    timestamp: datetime
    codigo: Optional[EanCodigo] = None
    produto_nome: Optional[str] = None
    acao: Literal["contado", "retirado", "cadastrado_automaticamente", MotivoLeitura]
    quantidade_apos: Optional[int] = None
    lido: bool
    origem: Optional[str] = None


class FonteSugestao(BaseModel):
    origem: OrigemProduto
    status: StatusSugestao
    motivo: str
    url: Optional[str] = None


class ProdutoSugestao(BaseModel):
    encontrado: bool = False
    nome: Optional[str] = None
    marca: Optional[str] = None
    conteudo: Optional[str] = None
    foto_url: Optional[str] = None
    origem: Optional[OrigemProduto] = None
    status: StatusSugestao
    fontes: list[FonteSugestao] = Field(default_factory=list)
