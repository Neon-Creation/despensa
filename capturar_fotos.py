"""Salva prévias JPEG via USB, sem selecionar modo USB nem alterar estoque.

Uso: python capturar_fotos.py 3 --porta /dev/ttyACM0
Também aceita ESP32_SERIAL_PORT, ESP32_SERIAL_BAUD e --saida.
"""

import argparse
import os
import re
import time
import uuid
from pathlib import Path

import serial

RAIZ = Path(__file__).resolve().parent
BAUD_RATE = 921600
PASTA_SAIDA = RAIZ / "generated" / "fotos-teste"
MAX_JPEG_BYTES = 5 * 1024 * 1024


def ler_exatamente(ser, tamanho, limite=None):
    """Lê um JPEG em partes, com prazo total limitado."""
    limite = limite if limite is not None else time.monotonic() + 20
    dados = bytearray()
    while len(dados) < tamanho:
        if time.monotonic() >= limite:
            raise TimeoutError("timeout lendo os bytes da imagem")
        parte = ser.read(tamanho - len(dados))
        if not parte:
            raise TimeoutError("timeout lendo os bytes da imagem")
        dados.extend(parte)
    return bytes(dados)


def capturar(ser, indice, total, pasta=None):
    print(f"[{indice}/{total}] solicitando foto...")
    ser.reset_input_buffer()
    ser.write(b"FOTO\n")
    ser.flush()
    limite = time.monotonic() + 20
    while time.monotonic() < limite:
        linha = ser.readline()
        match = re.search(rb"INICIO_FOTO\|[^|]*\|(\d+)", linha)
        if match:
            tamanho = int(match.group(1))
            break
    else:
        raise TimeoutError("a placa não respondeu ao comando FOTO")
    if not 4 <= tamanho <= MAX_JPEG_BYTES:
        raise ValueError("tamanho de JPEG inválido")
    dados = ler_exatamente(ser, tamanho, limite)
    while time.monotonic() < limite:
        if ser.readline().strip() == b"FIM_FOTO":
            break
    else:
        raise TimeoutError("FIM_FOTO não recebido")
    if dados[:2] != b"\xff\xd8" or dados[-2:] != b"\xff\xd9":
        raise ValueError("JPEG inválido; nenhuma foto foi salva")
    pasta = Path(pasta) if pasta is not None else PASTA_SAIDA
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"foto_teste_{uuid.uuid4().hex}_{indice:02d}.jpg"
    with destino.open("xb") as arquivo:
        arquivo.write(dados)
    print(f"[{indice}/{total}] salvo: {destino} ({len(dados)} bytes)")
    return destino


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quantidade", nargs="?", type=int, default=3)
    parser.add_argument("porta", nargs="?")
    parser.add_argument("--porta", dest="porta_opcao")
    parser.add_argument("--saida", type=Path)
    args = parser.parse_args(argv)
    porta = args.porta_opcao or args.porta or os.environ.get("ESP32_SERIAL_PORT")
    if not porta:
        parser.error("informe --porta ou ESP32_SERIAL_PORT")
    if not 1 <= args.quantidade <= 100:
        parser.error("quantidade deve estar entre 1 e 100")
    pasta = args.saida or Path(os.environ.get("ESP32_FOTOS_DIR", PASTA_SAIDA))
    fixtures = (RAIZ / "imagens").resolve()
    if pasta.resolve() == fixtures or fixtures in pasta.resolve().parents:
        parser.error("use uma pasta de saída fora de imagens/ (fixtures)")
    baud = int(os.environ.get("ESP32_SERIAL_BAUD", BAUD_RATE))
    print(f"Abrindo {porta} a {baud} baud...")
    with serial.Serial(porta, baud, timeout=1, write_timeout=3) as ser:
        time.sleep(3)
        ser.reset_input_buffer()
        for indice in range(1, args.quantidade + 1):
            capturar(ser, indice, args.quantidade, pasta)
            if indice < args.quantidade:
                time.sleep(2)
    print("Concluído; o comando FOTO não altera o estoque.")


if __name__ == "__main__":
    main()
