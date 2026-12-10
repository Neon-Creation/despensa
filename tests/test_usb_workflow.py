"""Integração USB sem placa, API externa, banco ou credenciais reais."""

import importlib.util
import queue
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

RAIZ = Path(__file__).resolve().parents[1]
JPEG = b"\xff\xd8teste\xff\xd9"


def carregar(nome):
    spec = importlib.util.spec_from_file_location(nome, RAIZ / f"{nome}.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class SerialFalsa:
    def __init__(self):
        self.linhas = queue.Queue()
        self.comandos = []
        self.dados = b""
        self.fechada = False

    def write(self, dados):
        self.comandos.append(dados)
        if dados == b"MODO_USB\n":
            self.linhas.put(b"ACK|MODO_USB\n")
        elif dados == b"MODO_WIFI\n":
            self.linhas.put(b"ACK|MODO_WIFI\n")
        elif dados == b"FOTO\n":
            self.dados = JPEG
            self.linhas.put(f"INICIO_FOTO|imagens/foto.jpg|{len(JPEG)}\n".encode())
            self.linhas.put(b"FIM_FOTO\n")
            self.linhas.put(b"FOTO_SERIAL_OK\n")

    def readline(self):
        try:
            return self.linhas.get(timeout=0.05)
        except queue.Empty:
            return b""

    def read(self, tamanho):
        dados, self.dados = self.dados[:tamanho], self.dados[tamanho:]
        return dados

    def flush(self):
        pass

    def reset_input_buffer(self):
        pass

    def close(self):
        self.fechada = True


def construir_leitor(modulo, serial):
    # Inicializa o leitor sem abrir portas nem iniciar o renovador periódico.
    leitor = modulo.LeitorSerial.__new__(modulo.LeitorSerial)
    leitor.ser = serial
    leitor.trava = threading.RLock()
    leitor.fila_quadros = queue.Queue(maxsize=2)
    leitor.fila_eventos = queue.Queue()
    leitor.geracao = 0
    leitor.ultimo_quadro = None
    leitor.vivo = True
    leitor.ack_usb = threading.Event()
    leitor.ack_wifi = threading.Event()
    leitor.ultimo_ack_usb = 0.0
    thread = threading.Thread(target=leitor._ler, daemon=True)
    thread.start()
    return leitor, thread


def test_importacoes_nao_abrem_porta_ou_carregam_env(monkeypatch):
    import serial
    monkeypatch.setattr(serial, "Serial", lambda *a, **kw: pytest.fail("porta real"))
    viewer = carregar("visualizador")
    assert viewer.leitor is None
    assert viewer.API_KEY == ""
    assert viewer.PASTA_FOTOS == RAIZ / "generated" / "fotos"
    carregar("capturar_fotos")


def test_handshake_frame_e_liberacao_wifi():
    viewer = carregar("visualizador")
    serial = SerialFalsa()
    leitor, thread = construir_leitor(viewer, serial)
    try:
        with leitor.trava:
            assert leitor.capturar(timeout=1) == JPEG
        assert serial.comandos[:2] == [b"MODO_USB\n", b"FOTO\n"]
        assert leitor.ack_usb.is_set()
    finally:
        leitor.fechar()
        thread.join(timeout=1)
    assert serial.comandos[-1] == b"MODO_WIFI\n"
    assert serial.fechada


def test_sem_ack_nao_solicita_frame():
    viewer = carregar("visualizador")
    leitor, thread = construir_leitor(viewer, SerialFalsa())
    try:
        leitor.ack_usb.wait = lambda timeout: False
        with leitor.trava, pytest.raises(TimeoutError, match="ACK"):
            leitor.capturar(timeout=1)
        assert b"FOTO\n" not in leitor.ser.comandos
    finally:
        leitor.fechar()
        thread.join(timeout=1)


def test_captura_fotos_e_passiva_e_valida_antes_de_salvar(tmp_path):
    captura = carregar("capturar_fotos")
    serial = SerialFalsa()
    destino = captura.capturar(serial, 1, 1, tmp_path)
    assert destino.read_bytes() == JPEG
    assert serial.comandos == [b"FOTO\n"]
    assert destino.parent == tmp_path


def test_captura_invalida_nao_salva(tmp_path):
    captura = carregar("capturar_fotos")
    serial = SerialFalsa()
    def pedir(dados):
        serial.comandos.append(dados)
        serial.dados = b"incorreto"
        serial.linhas.put(b"INICIO_FOTO|foto.jpg|9\n")
        serial.linhas.put(b"FIM_FOTO\n")
    serial.write = pedir
    with pytest.raises(ValueError, match="JPEG"):
        captura.capturar(serial, 1, 1, tmp_path / "fotos")
    assert not (tmp_path / "fotos").exists()


@pytest.mark.parametrize("leituras,uploads", [
    ([{"7891234567895": "EAN13"}] * 5, 1),
    ([{"7891234567895": "EAN13"}, {"7899876543215": "EAN13"}], 0),
    ([{"7891234567895": "EAN13"}] + [{}] * 4, 0),
    ([{"7891234567895": "EAN13", "7899876543215": "EAN13"}], 0),
])
def test_rajada_confirma_mesmo_ean_e_recusa_ambiguidade(monkeypatch, tmp_path, leituras, uploads):
    viewer = carregar("visualizador")
    comandos = []
    chamadas = []
    viewer.leitor = SimpleNamespace(trava=threading.RLock(), capturar=lambda: JPEG,
                                   escrever=comandos.append)
    viewer.PASTA_FOTOS = tmp_path
    viewer.INTERVALO_ENTRE_QUADROS_S = 0
    resultados = iter(leituras)
    monkeypatch.setattr(viewer, "decodificar", lambda jpg: next(resultados))
    def enviar(jpg, sessao):
        chamadas.append((jpg, sessao))
        return {"lido": True, "acao": "contado", "quantidade": 1}
    monkeypatch.setattr(viewer, "enviar_para_api", enviar)
    resultado = viewer.executar_sessao()
    assert len(chamadas) == uploads
    assert resultado["ok"] == bool(uploads)
    if uploads:
        assert chamadas[0][1] == resultado["sessao"]
        assert comandos == [b"LIDO\n", b"CADASTRADO\n"]
    else:
        assert comandos == [b"ERRO\n"]


def test_estado_firmware_wifi_usb_expiracao_sem_placa(tmp_path):
    """Executa as funções reais de modo/loop com GPIO, tempo e serial simulados."""
    import shutil
    import subprocess
    compilador = shutil.which("c++")
    if not compilador:
        pytest.skip("compilador C++ não disponível para simular o loop")
    firmware = (RAIZ / "firmware" / "esp32_cam.ino").read_text()
    globais = firmware.split("const unsigned long USB_LEASE_MS", 1)[1].split("void configurarCamera", 1)[0]
    funcoes = firmware[firmware.index("void selecionarModoUSB"):]
    stubs = r'''
#include <cassert>
#include <cstdint>
#include <deque>
#include <string>
#include <vector>
#include <algorithm>
using std::string;
struct String : string {
  String(const string& s): string(s) {}
  String(const char* s): string(s) {}
  void trim() {}
};
const int ESP_OK = 0;
int esp_efuse_mac_get_default(uint8_t* mac) {
  for (int i=0; i<6; ++i) mac[i]=i;
  return ESP_OK;
}
unsigned long agora = 0;
int botao = 1, uploads = 0, previas = 0, bipes = 0;
unsigned long millis() { return agora; }
void delay(unsigned long n) { agora += n; }
int digitalRead(int) { return botao; }
void digitalWrite(int, int) {}
const int LOW=0, HIGH=1, btnEntradaPin=42, buzzerPin=21, WL_CONNECTED=1;
const unsigned long WIFI_RECONEXAO_MS=15000;
bool wifiEsteveConectado=false;
unsigned long ultimoWiFiConectado=0;
struct SerialMock {
  std::deque<string> comandos;
  std::vector<string> linhas;
  int available() { return !comandos.empty(); }
  String readStringUntil(char) {
    auto c=comandos.front(); comandos.pop_front(); return String(c);
  }
  void println(const string& s) { linhas.push_back(s); }
} Serial;
struct WiFiMock { int status() { return WL_CONNECTED; } } WiFi;
struct PortalMock { bool process() { return false; } } portalWiFi;
void informarWiFiConectado() {}
void conectarWiFi() {}
void bipMedio() { bipes++; }
void tirarFoto(bool serial) { if(serial) previas++; else uploads++; }
'''
    programa = stubs + "\nconst unsigned long USB_LEASE_MS" + globais + funcoes + r'''
void comando(const char* texto) { Serial.comandos.push_back(texto); loop(); }
int main() {
  assert(!modoUSB);
  botao=LOW; loop(); loop(); assert(uploads==1);
  botao=HIGH; loop(); agora+=2000;
  comando("MODO_USB"); assert(modoUSB);
  assert(Serial.linhas.back()=="ACK|MODO_USB");
  botao=LOW; loop(); assert(uploads==1);
  assert(std::count(Serial.linhas.begin(), Serial.linhas.end(), "BOTAO")==1);
  comando("MODO_USB"); loop(); assert(uploads==1);
  agora+=USB_LEASE_MS+1; loop(); assert(!modoUSB && uploads==1);
  botao=HIGH; loop(); agora+=2000; botao=LOW; loop(); assert(uploads==2);
  botao=HIGH; loop(); comando("FOTO"); assert(!modoUSB && previas==1);
  comando("MODO_USB"); agora+=20000; comando("FOTO");
  agora+=11000; loop(); assert(!modoUSB); // FOTO passivo não renova concessão
  comando("MODO_USB"); agora+=20000; comando("MODO_USB");
  agora+=20000; loop(); assert(modoUSB);
  comando("MODO_WIFI"); assert(!modoUSB);
  comando("ERRO"); assert(bipes==2);
}
'''
    fonte = tmp_path / "firmware_loop.cpp"
    fonte.write_text(programa)
    binario = tmp_path / "firmware_loop"
    subprocess.run([compilador, "-std=c++11", str(fonte), "-o", str(binario)], check=True, capture_output=True)
    subprocess.run([str(binario)], check=True, capture_output=True)


def test_multipart_sessao_sem_quebra_extra(monkeypatch):
    from email.parser import BytesParser
    from email.policy import default
    viewer = carregar("visualizador")
    viewer.API_KEY = "chave-de-teste"
    enviados = []
    class Resposta:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return b'{"lido":true,"acao":"contado"}'
    def abrir(pedido, **kwargs):
        enviados.append(pedido)
        return Resposta()
    monkeypatch.setattr(viewer.urllib.request, "urlopen", abrir)
    viewer.enviar_para_api(JPEG, "sessao_teste-123")
    pedido = enviados[0]
    assert pedido.unredirected_hdrs["X-api-key"] == "chave-de-teste"
    mensagem = BytesParser(policy=default).parsebytes(
        f'Content-Type: {pedido.get_header("Content-type")}\r\n\r\n'.encode() + pedido.data
    )
    partes = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True)
              for p in mensagem.iter_parts()}
    assert partes == {"file": JPEG, "sessao": b"sessao_teste-123"}
