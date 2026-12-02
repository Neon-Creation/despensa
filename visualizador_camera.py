"""Visualizador da ESP32-CAM no navegador, usando o cabo USB como transporte.

O firmware gravado na placa responde ao comando serial ``FOTO`` com::

    INICIO_FOTO|<caminho>|<tamanho>
    <bytes JPEG>
    FIM_FOTO

Este módulo requisita frames em segundo plano e os publica como MJPEG em
``http://localhost:5001/`` (stream em ``/stream``, frame único em ``/frame``).

Uso::

    python3 visualizador_camera.py --porta /dev/ttyACM0

A porta serial pode ser fornecida em ``ESP32_SERIAL_PORT``. Os padrões para
``ESP32_SERIAL_BAUD`` e ``PORTA_HTTP`` são 921600 e 5001, respectivamente.
"""

import argparse
import os
import threading
import time

import serial
from flask import Flask, Response, jsonify

MAX_JPEG_BYTES = 5 * 1024 * 1024

app = Flask(__name__)

_cond = threading.Condition()
_ultimo_frame = None
_erro_serial = None
_quadros = 0


def _capturar_frame(ser):
    """Envia `FOTO` e devolve um JPEG íntegro, ou None se falhar."""
    ser.reset_input_buffer()
    ser.write(b"FOTO\n")
    ser.flush()

    limite = time.monotonic() + 10
    while time.monotonic() < limite:
        linha = ser.readline(512)
        if not linha.startswith(b"INICIO_FOTO|"):
            continue

        partes = linha.strip().split(b"|")
        if len(partes) != 3:
            return None
        try:
            tamanho = int(partes[2])
        except ValueError:
            return None
        if not 4 <= tamanho <= MAX_JPEG_BYTES:
            return None

        dados = bytearray()
        while len(dados) < tamanho and time.monotonic() < limite:
            pedaco = ser.read(min(tamanho - len(dados), 65536))
            if not pedaco:
                return None
            dados.extend(pedaco)
        if len(dados) != tamanho or not dados.startswith(b"\xff\xd8") or not dados.endswith(b"\xff\xd9"):
            return None
        while time.monotonic() < limite:
            if ser.readline(512).strip() == b"FIM_FOTO":
                return bytes(dados)
        return None

    return None


def _loop_camera(porta, baud):
    """Mantém a porta serial aberta e atualiza o último frame recebido."""
    global _ultimo_frame, _erro_serial, _quadros

    while True:
        try:
            with serial.Serial(porta, baud, timeout=1, write_timeout=1) as ser:
                # Solta o reset mantido pelo controle DTR da porta USB, sem
                # forçar o modo de download (isso reiniciaria a placa).
                ser.dtr = False
                ser.rts = False
                time.sleep(1.0)

                with _cond:
                    _erro_serial = None

                while True:
                    frame = _capturar_frame(ser)
                    if frame:
                        with _cond:
                            _ultimo_frame = frame
                            _quadros += 1
                            _cond.notify_all()
                    time.sleep(0.1)
        except (OSError, serial.SerialException) as exc:
            with _cond:
                _erro_serial = str(exc)
                _cond.notify_all()
            time.sleep(2)


@app.route("/", methods=["GET"])
def index():
    return Response(
        "<!doctype html><html lang='pt-br'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Câmera ESP32</title><style>"
        "body{margin:0;background:#0b1020;color:#e8ecf8;font-family:system-ui,sans-serif;text-align:center}"
        "h1{font-size:1.2rem;padding:14px 0 4px;margin:0}"
        "p{opacity:.7;font-size:.85rem;margin:0 0 12px}"
        "#mira{position:relative;display:inline-block}"
        "img{width:640px;max-width:94vw;border:2px solid #33406b;border-radius:10px;background:#111}"
        ".alvo{position:absolute;inset:20% 15%;border:2px dashed #38d996;border-radius:8px;"
        "box-shadow:0 0 0 9999px rgba(0,0,0,.35);pointer-events:none}"
        "</style></head><body>"
        "<h1>ESP32-CAM &mdash; câmera ao vivo</h1>"
        "<p>Stream USB serial via <code>FOTO</code>. Atualização contínua.</p>"
        "<div id='mira'><img src='/stream' alt='Câmera ao vivo'><div class='alvo'></div></div>"
        "</body></html>",
        mimetype="text/html",
    )


@app.route("/stream", methods=["GET"])
def stream():
    def gerar():
        visto = None
        while True:
            with _cond:
                _cond.wait_for(
                    lambda: _ultimo_frame is not None and _ultimo_frame is not visto,
                )
                jpeg = _ultimo_frame
                visto = _ultimo_frame
            if jpeg is None:
                continue
            yield (
                b"--frame\r\nContent-Type: image/jpeg\r\n"
                + b"Content-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n"
                + jpeg + b"\r\n"
            )

    return Response(
        gerar(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )


@app.route("/frame", methods=["GET"])
def frame():
    with _cond:
        jpeg = _ultimo_frame
    if jpeg is None:
        return "", 404
    return Response(jpeg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.route("/status", methods=["GET"])
def status():
    with _cond:
        return jsonify(
            {
                "quadros": _quadros,
                "tamanho": len(_ultimo_frame) if _ultimo_frame else 0,
                "erro": _erro_serial,
            }
        )


def main():
    parser = argparse.ArgumentParser(description="Abra a prévia USB da ESP32-CAM no navegador.")
    parser.add_argument("--porta", default=os.environ.get("ESP32_SERIAL_PORT"))
    parser.add_argument("--baud", type=int, default=os.environ.get("ESP32_SERIAL_BAUD", "921600"))
    parser.add_argument("--porta-http", type=int, default=os.environ.get("PORTA_HTTP", "5001"))
    args = parser.parse_args()
    if not args.porta:
        parser.error("informe a porta serial em --porta ou ESP32_SERIAL_PORT")
    if args.baud < 1 or not 1 <= args.porta_http <= 65535:
        parser.error("informe um baud positivo e uma porta HTTP entre 1 e 65535")

    threading.Thread(target=_loop_camera, args=(args.porta, args.baud), daemon=True).start()
    print(
        f"Visualizador da câmera em http://127.0.0.1:{args.porta_http}",
        flush=True,
    )
    app.run(host="127.0.0.1", port=args.porta_http, threaded=True)


if __name__ == "__main__":
    main()
