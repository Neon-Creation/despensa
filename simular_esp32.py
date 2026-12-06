"""Simula a ESP32-CAM localmente: captura -> POST /upload -> resposta da API.

O corpo multipart é montado exatamente como no firmware (``esp32_cam.ino``) e
a resposta é interpretada com as mesmas regras de bipes/mensagens seriais.
Por padrão, inicia uma API FastAPI local com um banco temporário que contém o
produto da imagem de exemplo.

Exemplos:
    python3 simular_esp32.py imagens/miojo.jpg
    python3 simular_esp32.py imagens/miojo.jpg --url http://localhost:8000/upload
"""

import argparse
import json
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

import requests

RAIZ = Path(__file__).resolve().parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from zbar_compat import garantir_zbar  # noqa: E402

garantir_zbar()

BOUNDARY = "ESP32CAMBoundary"  # igual ao firmware
EAN_EXEMPLO = "7891079013373"


def montar_multipart(jpeg: bytes, nome_arquivo: str = "foto.jpg", *, sessao=None) -> bytes:
    """Reproduz o corpo montado por ``enviarFotoHTTP`` no firmware."""
    cabecalho = (
        f"--{BOUNDARY}\r\n"
        'Content-Disposition: form-data; name="sessao"\r\n\r\n'
        f"{sessao or uuid4().hex}\r\n--{BOUNDARY}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{nome_arquivo}"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode("latin-1")
    rodape = f"\r\n--{BOUNDARY}--\r\n".encode("latin-1")
    return cabecalho + jpeg + rodape


def interpretar_resposta(texto: str) -> dict:
    """Equivalente ao ``processarRespostaHTTP`` do firmware."""
    try:
        dados = json.loads(texto)
    except json.JSONDecodeError:
        dados = {}
    if not isinstance(dados, dict):
        dados = {}
    lido = dados.get("lido")
    acao = dados.get("acao") or ""
    mensagem = dados.get("mensagem") or ""
    motivo = dados.get("motivo") or ""
    codigo = dados.get("codigo")
    quantidade = dados.get("quantidade")

    if motivo == "ambiguo" or acao == "ambiguo" or dados.get("ambiguo") is True:
        return {"lido": False, "bipes": "4 curtos", "serial": "RESULTADO|AMBIGUO", "mensagem": mensagem}
    if isinstance(lido, bool) and motivo in ("imagem_invalida", "nao_suportado"):
        return {"lido": False, "bipes": "longo", "serial": "RESULTADO|IMAGEM_INVALIDA_OU_NAO_SUPORTADA", "mensagem": mensagem}
    if lido is False:
        return {"lido": False, "bipes": "2 medios", "serial": "", "mensagem": mensagem}

    if lido is True and isinstance(codigo, str) and codigo and acao == "contado" and type(quantidade) is int and quantidade > 0:
        return {
            "lido": True,
            "bipes": "curto + longo",
            "serial": "LIDO, CADASTRADO",
            "mensagem": f"contado: {dados.get('produto')} (qtd {dados.get('quantidade')})",
        }
    if lido is True and isinstance(codigo, str) and codigo and acao == "erro":
        return {"lido": True, "bipes": "3 curtos", "serial": "LIDO", "mensagem": mensagem}
    return {"lido": False, "bipes": "erro de rede", "serial": "RESULTADO|RESPOSTA_INCERTA", "mensagem": mensagem}


def descrever_resposta(texto: str) -> dict:
    """Interpreta e imprime o que a ESP32 faria (buzzer e porta serial)."""
    resultado = interpretar_resposta(texto)
    print("\nResposta recebida (JSON):", texto)
    print(f"ESP32: travaLeitura={str(resultado['lido']).lower()}")
    if resultado["serial"]:
        print(f"ESP32: serial -> {resultado['serial']}")
    print(f"ESP32: bip {resultado['bipes']} -> {resultado['mensagem']}")
    return resultado


def quantidade_no_banco(caminho_db: Path, codigo: str):
    with sqlite3.connect(caminho_db) as conn:
        linha = conn.execute(
            "SELECT quantidade FROM produtos WHERE codigo = ?", (codigo,)
        ).fetchone()
    return linha[0] if linha else None


def codigo_da_imagem(jpeg: bytes):
    """Decodifica localmente só para mostrar o antes/depois no banco."""
    import io

    from PIL import Image, ImageOps

    from comum import ler_codigo_rapido_em_memoria

    imagem = ImageOps.exif_transpose(Image.open(io.BytesIO(jpeg))).convert("RGB")
    return next(iter(ler_codigo_rapido_em_memoria(imagem)), None)


@contextmanager
def iniciar_api_local(porta: int, caminho_db: Path, chave: str, chave_dashboard: str):
    """Sobe o app FastAPI em thread separada, apontando para um banco temporário."""
    from api.config import settings

    settings.DATABASE_PATH = str(caminho_db)
    settings.DATABASE_URL = None
    settings.API_KEY_ESP32 = None
    settings.API_KEY_DASHBOARD = chave_dashboard
    settings.API_KEY_VISUALIZADOR = chave
    from api.main import app
    from api.services.database import upsert_produto

    import uvicorn

    upsert_produto(EAN_EXEMPLO, "Macarrão instantâneo", quantidade=1)
    servidor = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=porta,
            log_level="warning",
            access_log=False,
        )
    )
    thread = threading.Thread(target=servidor.run, daemon=True)
    thread.start()
    while not servidor.started and thread.is_alive():
        time.sleep(0.05)
    if not servidor.started:
        raise RuntimeError("Não foi possível iniciar a API local")
    try:
        yield
    finally:
        servidor.should_exit = True
        thread.join(timeout=5)


def enviar_foto(url: str, chave: str, jpeg: bytes):
    corpo = montar_multipart(jpeg)
    print(f"HTTP: enviando {len(corpo)} bytes...")
    return requests.post(
        url,
        data=corpo,
        headers={
            "X-API-Key": chave,
            "Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
        },
        timeout=30,
        allow_redirects=False,
    )


def resolver_imagem(nome: str) -> Path:
    caminho = Path(nome).expanduser()
    if caminho.is_file():
        return caminho
    return RAIZ / "imagens" / nome


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("imagem", nargs="?", default="imagens/miojo.jpg")
    parser.add_argument("--url", help="URL de uma API já rodando (padrão: sobe uma local)")
    parser.add_argument("--porta", type=int, default=8000)
    parser.add_argument("--chave", help="Chave de upload (padrão: API_KEY_VISUALIZADOR)")
    parser.add_argument(
        "--cadastrar",
        action="store_true",
        help="se o EAN não estiver cadastrado, cadastra com a chave do dashboard e reenvia a foto",
    )
    parser.add_argument("--nome", default="Produto identificado via API")
    parser.add_argument("--marca", default="")
    parser.add_argument("--conteudo", default="")
    args = parser.parse_args(argv)

    caminho_imagem = resolver_imagem(args.imagem)
    if not caminho_imagem.is_file():
        print(f"Imagem não encontrada: {caminho_imagem}", file=sys.stderr)
        return 2

    # Simula esp_camera_fb_get(): o JPEG sai da câmera já pronto para envio.
    jpeg = caminho_imagem.read_bytes()
    print(f"ESP32: foto capturada ({len(jpeg)} bytes) -> {caminho_imagem.name}")

    from api.config import settings

    chave = args.chave or (settings.API_KEY_VISUALIZADOR if args.url else None)
    if args.url and not chave:
        parser.error("configure API_KEY_VISUALIZADOR ou informe --chave para a API externa")
    chave = chave or secrets.token_urlsafe(24)
    chave_dashboard = settings.API_KEY_DASHBOARD if args.url else secrets.token_urlsafe(24)
    if args.cadastrar and not chave_dashboard:
        parser.error("configure API_KEY_DASHBOARD para cadastrar na API externa")
    url = args.url or f"http://127.0.0.1:{args.porta}/upload"
    codigo = codigo_da_imagem(jpeg)

    with tempfile.TemporaryDirectory(prefix="despensa_esp32_") as temporario:
        caminho_db = Path(temporario) / "despensa.db"
        api_local = nullcontext() if args.url else iniciar_api_local(
            args.porta, caminho_db, chave, chave_dashboard
        )
        with api_local:
            return simular_captura(args, url, chave, chave_dashboard, jpeg, codigo, caminho_db)


def simular_captura(args, url, chave, chave_dashboard, jpeg, codigo, caminho_db):
    mostrar_banco = codigo is not None and not args.url
    print(f"EAN na foto: {codigo}")
    if mostrar_banco:
        print(f"Quantidade antes: {quantidade_no_banco(caminho_db, codigo)}")

    try:
        resposta = enviar_foto(url, chave, jpeg)
        print(f"HTTP POST -> {resposta.status_code}")
        if resposta.status_code != 200:
            print(resposta.text)
            return 1

        resultado = descrever_resposta(resposta.text)
        if resultado["serial"] == "RESULTADO|RESPOSTA_INCERTA":
            return 1
        if mostrar_banco:
            print(f"EAN {codigo} | quantidade depois: {quantidade_no_banco(caminho_db, codigo)}")

        dados_primeira = json.loads(resposta.text)
        if args.cadastrar and dados_primeira.get("acao") == "erro" and dados_primeira.get("codigo"):
            ean = dados_primeira["codigo"]
            url_produto = url.rsplit("/upload", 1)[0] + "/produto/" + ean
            print(f"\nProduto novo -> POST {url_produto}")
            cadastro = requests.post(
                url_produto,
                headers={"X-API-Key": chave_dashboard},
                json={"nome": args.nome, "marca": args.marca, "conteudo": args.conteudo},
                timeout=30,
                allow_redirects=False,
            )
            print(f"HTTP POST -> {cadastro.status_code} {cadastro.text}")
            if cadastro.status_code != 200:
                return 1
            print("\nSimulando nova captura com a mesma foto após o cadastro...")
            resposta2 = enviar_foto(url, chave, jpeg)
            print(f"HTTP POST -> {resposta2.status_code}")
            descrever_resposta(resposta2.text)
            if resposta2.status_code != 200:
                return 1
            if mostrar_banco:
                print(f"EAN {ean} | quantidade final: {quantidade_no_banco(caminho_db, ean)}")
    except requests.RequestException as erro:
        print(f"Falha ao consultar a API: {erro}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
