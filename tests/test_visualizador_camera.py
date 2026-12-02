"""Protocolo da prévia USB, com serial simulada."""

from io import BytesIO

from visualizador_camera import _capturar_frame, app


class SerialSimulada(BytesIO):
    def reset_input_buffer(self):
        pass

    def write(self, comando):
        assert comando == b"FOTO\n"
        return len(comando)


def test_captura_ignora_caminho_e_le_jpeg_completo():
    jpeg = b"\xff\xd8conteudo\xff\xd9"
    dados = b"\nINICIO_FOTO|imagens/foto.jpg|" + str(len(jpeg)).encode() + b"\n"
    serial = SerialSimulada(dados + jpeg + b"\nFIM_FOTO\r\n")
    assert _capturar_frame(serial) == jpeg


def test_captura_descarta_frame_truncado():
    serial = SerialSimulada(b"INICIO_FOTO|foto.jpg|200\n\xff\xd8")
    assert _capturar_frame(serial) is None


def test_pagina_da_previa_sem_placa():
    cliente = app.test_client()
    assert cliente.get("/").status_code == 200
    assert cliente.get("/frame").status_code == 404
    assert cliente.get("/status").get_json() == {"quadros": 0, "tamanho": 0, "erro": None}
