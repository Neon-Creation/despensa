#include "esp_camera.h"
#include "esp_system.h"
#include "esp_heap_caps.h"
#include "esp_mac.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>
#include <WiFiManager.h>
#include <time.h>
#include "secrets.h"

// --- PINOS INTERNOS DA CÂMERA (Freenove ESP32-S3-CAM) ---
#define PWDN_GPIO_NUM  -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM  15
#define SIOD_GPIO_NUM  4
#define SIOC_GPIO_NUM  5
#define Y9_GPIO_NUM    16
#define Y8_GPIO_NUM    17
#define Y7_GPIO_NUM    18
#define Y6_GPIO_NUM    12
#define Y5_GPIO_NUM    10
#define Y4_GPIO_NUM    8
#define Y3_GPIO_NUM    9
#define Y2_GPIO_NUM    11
#define VSYNC_GPIO_NUM 6
#define HREF_GPIO_NUM  7
#define PCLK_GPIO_NUM  13

// --- PINOS DO BOTÃO E LED ---
const int btnEntradaPin = 42; // Botão de Entrada (conectado ao GND)
const int ledPin        = 2;  // LED indicador da placa
const int buzzerPin = 21; // Defina o pino onde conectou o positivo (S) do buzzer ativo
// Referência relativa mantida no cabeçalho USB para leitores legados.
// O visualizador só mantém o JPEG em memória e ignora este campo.
const char* CAMINHO_FOTO_NOTEBOOK = "imagens/foto.jpg";

// --- TIMEOUTS / RETRY ---
const unsigned long HTTP_TIMEOUT_MS = 15000;
const unsigned long WIFI_RECONEXAO_MS = 15000;
WiFiManager portalWiFi;
bool wifiEsteveConectado = false;
unsigned long ultimoWiFiConectado = 0;

// USB só assume o botão com confirmação explícita e uma concessão renovável.
const unsigned long USB_LEASE_MS = 30000;
const unsigned long DEBOUNCE_MS = 1500;
bool modoUSB = false;
unsigned long ultimoContatoUSB = 0;
unsigned long ultimoClique = 0;
bool houveClique = false;
bool travaLeitura = false; // Variável global para travar a câmera

String idDaPlaca() {
  uint8_t mac[6];
  if (esp_efuse_mac_get_default(mac) != ESP_OK) return "";
  char id[13];
  snprintf(id, sizeof(id), "%02X%02X%02X%02X%02X%02X",
           mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
  return String(id);
}

void configurarCamera() {
  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;

  // XGA preserva mais detalhes das barras; aumenta o JPEG e o tempo de envio.
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size   = FRAMESIZE_XGA;    // 1024x768
  config.jpeg_quality = 10;             // Menor número = menor compressão
  config.fb_location  = CAMERA_FB_IN_PSRAM;
  config.grab_mode    = CAMERA_GRAB_LATEST;
  config.fb_count     = 2;

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("ERRO na camera: 0x%x\n", err);
    return;
  }

  sensor_t * s = esp_camera_sensor_get();
  if (s) {
    s->set_quality(s, 10);
    s->set_sharpness(s, 2);
  }
}

// --- BUZZER ---
void bip(unsigned long duracaoMs) {
  digitalWrite(buzzerPin, HIGH);
  delay(duracaoMs);
  digitalWrite(buzzerPin, LOW);
}

void bipCurto()   { bip(50); }
void bipMedio()   { bip(150); }
void bipLongo()   { bip(400); }
void bipErroRede(){ bip(800); }

// --- WIFI ---
void informarWiFiConectado() {
  // Reduz o pico de corrente do rádio; pode reduzir o alcance da conexão.
  WiFi.setTxPower(WIFI_POWER_11dBm);
  if (strncmp(API_URL, "https://", 8) == 0) {
    configTime(0, 0, "pool.ntp.org", "time.google.com");
  }
  Serial.print("WiFi conectado: ");
  Serial.println(WiFi.localIP());
}

void conectarWiFi() {
  if (!portalWiFi.getConfigPortalActive() && portalWiFi.autoConnect("ESP32-CAM-Setup")) {
    informarWiFiConectado();
  }
}

// --- ENVIO HTTP(S) MULTIPART ---
// Uma sessão identifica um clique físico, incluindo a repetição do mesmo JPEG.
String criarSessaoCaptura() {
  uint32_t aleatorio[4];
  esp_fill_random(aleatorio, sizeof(aleatorio));
  char sessao[64];
  snprintf(sessao, sizeof(sessao), "%012llx-%08lx%08lx%08lx%08lx",
           (unsigned long long)ESP.getEfuseMac(),
           (unsigned long)aleatorio[0], (unsigned long)aleatorio[1],
           (unsigned long)aleatorio[2], (unsigned long)aleatorio[3]);
  return String(sessao);
}

bool enviarFotoHTTP(camera_fb_t* fb, const String& sessao, String& respostaJson, int& httpCode) {
  httpCode = 0;
  respostaJson = "";
  if (WiFi.status() != WL_CONNECTED) return false;

  const bool https = strncmp(API_URL, "https://", 8) == 0;
  const char* boundary = "ESP32CAMBoundary";

  WiFiClientSecure clienteSeguro;
  WiFiClient clienteSimples;
  HTTPClient http;

  if (https) {
    if (strlen(CA_CERT_ROOT) == 0) {
      Serial.println("ERRO: API_URL https exige CA_CERT_ROOT no secrets.h.");
      return false;
    }
    clienteSeguro.setCACert(CA_CERT_ROOT);
    clienteSeguro.setHandshakeTimeout(5);
    if (!http.begin(clienteSeguro, API_URL)) {
      Serial.println("ERRO: http.begin falhou.");
      return false;
    }
  } else {
    if (!http.begin(clienteSimples, API_URL)) {
      Serial.println("ERRO: http.begin falhou.");
      return false;
    }
  }

  http.setConnectTimeout(5000);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("X-API-Key", API_KEY);
  http.addHeader("X-ESP32-ID", idDaPlaca());
  http.addHeader("Content-Type", String("multipart/form-data; boundary=") + boundary);

  String head = String("--") + boundary + "\r\n";
  head += "Content-Disposition: form-data; name=\"sessao\"\r\n\r\n";
  head += sessao + "\r\n--" + boundary + "\r\n";
  head += "Content-Disposition: form-data; name=\"file\"; filename=\"foto.jpg\"\r\n";
  head += "Content-Type: image/jpeg\r\n\r\n";
  const String tail = String("\r\n--") + boundary + "--\r\n";

  const size_t total = head.length() + fb->len + tail.length();
  // Guarda o JPEG multipart preferencialmente na PSRAM, preservando RAM de WiFi/TLS.
  uint8_t* corpo = (uint8_t*)heap_caps_malloc(total, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!corpo) corpo = (uint8_t*)malloc(total);
  if (!corpo) {
    Serial.println("ERRO: sem memoria para montar o multipart.");
    http.end();
    return false;
  }

  size_t offset = 0;
  memcpy(corpo + offset, head.c_str(), head.length());
  offset += head.length();
  memcpy(corpo + offset, fb->buf, fb->len);
  offset += fb->len;
  memcpy(corpo + offset, tail.c_str(), tail.length());

  Serial.printf("HTTP: enviando %u bytes...\n", (unsigned)total);
  httpCode = http.POST(corpo, total);

  bool ok = false;
  if (httpCode > 0) {
    respostaJson = http.getString();
    ok = (httpCode == 200);
    Serial.printf("HTTP POST -> %d\n", httpCode);
    if (!ok) Serial.println(respostaJson);
  } else {
    Serial.printf("HTTP POST falhou: %s\n", http.errorToString(httpCode).c_str());
  }

  free(corpo);
  http.end();
  return ok;
}

// --- PROCESSAMENTO DA RESPOSTA JSON ---
void processarRespostaHTTP(const String& respostaJson) {
  JsonDocument doc;
  DeserializationError erro = deserializeJson(doc, respostaJson);

  if (erro) {
    Serial.println("RESULTADO|RESPOSTA_INCERTA");
    Serial.printf("JSON invalido: %s. Confira o estoque antes de repetir.\n", erro.c_str());
    bipErroRede();
    return;
  }

  const char* acao = doc["acao"] | "";
  const char* mensagem = doc["mensagem"] | "";
  const char* codigo = doc["codigo"] | "";
  const char* motivo = doc["motivo"] | "";

  // Ambiguidade nunca confirma estoque nem solicita reenvio automático.
  if (strcmp(motivo, "ambiguo") == 0 || strcmp(acao, "ambiguo") == 0 || (doc["ambiguo"] | false)) {
    Serial.println("RESULTADO|AMBIGUO");
    Serial.println("Mais de um codigo: enquadre apenas um produto e pressione novamente.");
    for (int i = 0; i < 4; i++) { bipCurto(); delay(80); }
  } else if (!doc["lido"].is<bool>()) {
    Serial.println("RESULTADO|RESPOSTA_INCERTA");
    Serial.println("Resposta sem resultado valido. Confira o estoque antes de repetir.");
    bipErroRede();
  } else if (strcmp(motivo, "imagem_invalida") == 0 || strcmp(motivo, "nao_suportado") == 0) {
    Serial.println("RESULTADO|IMAGEM_INVALIDA_OU_NAO_SUPORTADA");
    bipLongo();
  } else if (!doc["lido"].as<bool>()) {
    Serial.println("RESULTADO|SEM_CODIGO");
    for (int i = 0; i < 2; i++) { bipMedio(); delay(150); }
  } else if (strlen(codigo) > 0 && strcmp(acao, "contado") == 0
             && doc["quantidade"].is<int>() && doc["quantidade"].as<int>() > 0) {
    travaLeitura = true;
    Serial.println("LIDO");
    bipCurto();
    bipLongo();
    Serial.println("CADASTRADO");
    Serial.println("RESULTADO|CONTADO");
  } else if (strlen(codigo) > 0 && strcmp(acao, "erro") == 0) {
    travaLeitura = true;
    Serial.println("LIDO");
    Serial.println("RESULTADO|NAO_CADASTRADO");
    for (int i = 0; i < 3; i++) { bipCurto(); delay(80); }
  } else {
    Serial.println("RESULTADO|RESPOSTA_INCERTA");
    Serial.println("Resposta inesperada. Confira o estoque antes de repetir.");
    bipErroRede();
  }
  if (strlen(mensagem) > 0) Serial.println(mensagem);
}

void tirarFoto(bool somenteSerial) {
  digitalWrite(ledPin, HIGH);

  // Descarta os dois buffers antigos antes de obter um quadro atual.
  // Só um JPEG é enviado: quadros diferentes exigiriam confirmação no servidor.
  for (int i = 0; i < 2; i++) {
    camera_fb_t* antigo = esp_camera_fb_get();
    if (antigo) esp_camera_fb_return(antigo);
  }
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("ERRO: Falha ao capturar a imagem.");
    digitalWrite(ledPin, LOW);
    return;
  }

  if (!somenteSerial) {
    const String sessao = criarSessaoCaptura();
    String respostaJson;
    int httpCode = 0;
    bool recebido = enviarFotoHTTP(fb, sessao, respostaJson, httpCode);
    // A API deduplica a sessão. Uma única repetição mantém imagem e chave iguais.
    if (!recebido && (httpCode < 0 || httpCode >= 500)) {
      Serial.println("HTTP: repetindo a mesma sessao uma unica vez...");
      portalWiFi.process();
      delay(600);
      recebido = enviarFotoHTTP(fb, sessao, respostaJson, httpCode);
    }
    if (recebido) {
      processarRespostaHTTP(respostaJson);
    } else {
      bipErroRede();
      if (httpCode == 401 || httpCode == 403) {
        Serial.println("RESULTADO|ERRO_AUTENTICACAO");
      } else if (httpCode == 429) {
        Serial.println("RESULTADO|LIMITE_REQUISICOES");
      } else {
        Serial.println("RESULTADO|ERRO_TRANSPORTE");
      }
      if (httpCode < 0 || httpCode >= 500) {
        Serial.println("Resultado incerto: confira o estoque antes de pressionar novamente.");
      } else {
        Serial.println("Envio nao confirmado. Verifique WiFi e configuracao da API.");
      }
      // Não repassar a USB: a primeira tentativa pode já ter alterado o estoque.
    }
    esp_camera_fb_return(fb);
    digitalWrite(ledPin, LOW);
    return;
  }

  // FOTO é prévia USB: não envia à API nem altera o estoque.
  // Mantém os três campos do cabeçalho aceitos pelos leitores existentes.
  Serial.printf("\nINICIO_FOTO|%s|%u\n", CAMINHO_FOTO_NOTEBOOK, fb->len);

  // Transfere os bytes da imagem JPG diretamente pela porta USB
  Serial.write(fb->buf, fb->len);

  Serial.println("\nFIM_FOTO");

  esp_camera_fb_return(fb);
  digitalWrite(ledPin, LOW);
  Serial.println("FOTO_SERIAL_OK");
}

void setup() {
  pinMode(buzzerPin, OUTPUT);
  digitalWrite(buzzerPin, LOW); // Garante que o buzzer comece desligado
  Serial.begin(921600); // Mesma velocidade configurada no visualizador USB
  Serial.println("ESP32_ID|" + idDaPlaca());
  pinMode(btnEntradaPin, INPUT_PULLUP);
  pinMode(ledPin, OUTPUT);
  digitalWrite(ledPin, LOW);

  configurarCamera();
  Serial.println("Camera XGA (1024x768) pronta. Botao 42: enviar; FOTO: previa USB.");

  portalWiFi.setConfigPortalBlocking(false);
  portalWiFi.setConfigPortalTimeout(120);
  portalWiFi.setConnectTimeout(20);
  portalWiFi.setWiFiAutoReconnect(true);
  portalWiFi.setAPCallback([](WiFiManager*) {
    Serial.println("Conecte-se a ESP32-CAM-Setup e abra http://192.168.4.1");
  });
  conectarWiFi();
}

void selecionarModoUSB(bool ativo) {
  const bool mudou = modoUSB != ativo;
  modoUSB = ativo;
  ultimoContatoUSB = millis();
  // Trocar de modo com o botão pressionado não cria outro clique.
  if (mudou && digitalRead(btnEntradaPin) == LOW) travaLeitura = true;
  Serial.println(ativo ? "ACK|MODO_USB" : "ACK|MODO_WIFI");
}

void loop() {
  if (modoUSB && millis() - ultimoContatoUSB >= USB_LEASE_MS) {
    selecionarModoUSB(false);
  }
  if (portalWiFi.process()) informarWiFiConectado();

  if (WiFi.status() == WL_CONNECTED) {
    wifiEsteveConectado = true;
    ultimoWiFiConectado = millis();
  } else if (!modoUSB && wifiEsteveConectado && millis() - ultimoWiFiConectado >= WIFI_RECONEXAO_MS) {
    wifiEsteveConectado = false;
    conectarWiFi();
  }

  if (Serial.available() > 0) {
    String comando = Serial.readStringUntil('\n');
    comando.trim();

    if (comando == "MODO_USB") {
      selecionarModoUSB(true);
    }
    else if (comando == "MODO_WIFI") {
      selecionarModoUSB(false);
    }
    else if (comando == "FOTO") {
      tirarFoto(true);
    }
    else if (comando == "ID") {
      Serial.println("ESP32_ID|" + idDaPlaca());
    }
    else if (comando == "LIDO") {
      travaLeitura = true;
      // Bipe curto e agudo avisando que a câmera capturou o código
      digitalWrite(buzzerPin, HIGH);
      delay(50);
      digitalWrite(buzzerPin, LOW);
    }
    else if (comando == "ERRO") {
      bipMedio();
      delay(150);
      bipMedio();
    }
    else if (comando == "CADASTRADO") {
      // Bipe longo avisando que o produto foi salvo no banco de dados
      digitalWrite(buzzerPin, HIGH);
      delay(400);
      digitalWrite(buzzerPin, LOW);
    }
  }

  if (digitalRead(btnEntradaPin) == HIGH) {
    travaLeitura = false;
  }
  else if (digitalRead(btnEntradaPin) == LOW && !travaLeitura) {
    travaLeitura = true;
    if (!houveClique || millis() - ultimoClique >= DEBOUNCE_MS) {
      houveClique = true;
      ultimoClique = millis();
      if (modoUSB) {
        Serial.println("BOTAO");
      } else {
        if (WiFi.status() != WL_CONNECTED) conectarWiFi();
        tirarFoto(false);
      }
    }
    delay(200);
  }
}
